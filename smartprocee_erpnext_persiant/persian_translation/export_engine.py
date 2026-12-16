"""Dedicated retrieval pipeline for the Excel export operation.

The grid reads one page at a time and is allowed to pay for a page-sized query.
The export reads the whole matching set once. Keeping the two paths apart is what
makes a filtered export linear in the size of the data instead of quadratic, and
what removes the repeated count, installed-app, scan-status and metadata setup
from every page.

The query, ordering, filtering and sorting rules here mirror ``service.get_rows``
and ``service._filtered_payloads`` exactly, so a workbook keeps the same rows in
the same order as the grid and as every earlier export.
"""

from __future__ import annotations

import frappe
from pypika import Order

from smartprocee_erpnext_persiant.persian_translation import service

# Progress and cancellation are checked every this many candidate rows. That is
# frequent enough for a large export to stay cancellable while keeping the
# number of progress commits small.
PROGRESS_EVERY = 5000


def collect_rows(
	search=None,
	app=None,
	status=None,
	kind=None,
	sort_by=None,
	sort_order="asc",
	*,
	on_stage=None,
	on_progress=None,
	check_active=None,
	progress_every: int = PROGRESS_EVERY,
) -> list[dict]:
	"""Read, resolve, filter and sort every matching export row exactly once.

	Callbacks are intentionally small:
	* ``on_stage(stage, info)`` runs at a stage boundary (``reading``,
	  ``resolving``, ``resolved``);
	* ``on_progress(stage, processed, total)`` runs at bounded intervals while
	  resolving candidate rows;
	* ``check_active()`` may raise when the worker lost ownership or the user
	  requested cancellation.
	"""
	search = (search or "").strip()
	app = (app or "").strip()
	kind = (kind or "").strip()
	status = status or "all"
	sort_by = (sort_by or "").strip()
	sort_order = "desc" if (sort_order or "").strip().casefold() == "desc" else "asc"

	table = frappe.qb.DocType(service.SOURCE_DOCTYPE)
	query = frappe.qb.from_(table).select(
		table.name,
		table.app,
		table.module,
		table.source_path,
		table.source_text,
		table.context,
	)
	if app:
		query = query.where(table.app == app)
	if search and service._search_narrows(search):
		query = service._narrow_by_search(query, table, search)

	sql_column = service.SQL_SORT_COLUMNS.get(sort_by)
	python_sort = bool(sort_by) and sql_column is None
	if sql_column:
		query = query.orderby(
			getattr(table, sql_column),
			order=Order.desc if sort_order == "desc" else Order.asc,
		).orderby(table.name)
	else:
		query = query.orderby(table.app).orderby(table.source_text).orderby(table.context).orderby(table.name)

	if on_stage:
		on_stage("reading", {"indeterminate": True})
	if check_active:
		check_active()

	records = query.run(as_dict=True)

	if check_active:
		check_active()
	total_candidates = len(records)
	if on_stage:
		on_stage("resolving", {"total": total_candidates})

	# Load the resolver inputs once for the whole export. They are operation-local
	# references to Frappe's own cached dictionaries; nothing new is cached
	# globally and no invalidation path is bypassed.
	if records:
		service.prefetch(row.source_path for row in records)
	merged = service.merged_translations()
	overrides = service.load_overrides()
	catalogue = service.load_catalogue_translations()

	needs_python_filter = bool(search) or bool(kind) or status != "all"
	rows: list[dict] = []
	processed = 0
	chunk = max(int(progress_every or PROGRESS_EVERY), 1)

	for row in records:
		source = row.source_text
		context = row.context or ""
		source_path = row.source_path or ""
		place = service.resolve(source_path, source, context)
		specific = merged.get(f"{source}:{context}") if context else ""
		current = specific if (context and specific) else (merged.get(source) or "")
		key = (source, context)
		changed = key in overrides and (overrides[key] or "") != (catalogue.get(key) or "")
		payload = {
			"name": row.name,
			"app": row.app,
			"module": row.module or "",
			"source_path": source_path,
			"source_text": source,
			"context": context,
			"kind": place.kind,
			"location": place.label,
			"other_locations": place.others,
			"current_translation": current,
			"changed": changed,
			"identity": service.translation_identity(source, context),
		}
		payload["status"] = service.row_status(payload)
		if needs_python_filter and not (
			service._matches_search(payload, search)
			and service._matches_status(payload, status)
			and service._matches_kind(payload, kind)
		):
			processed += 1
			if processed % chunk == 0 or processed == total_candidates:
				if check_active:
					check_active()
				if on_progress:
					on_progress("resolving", processed, total_candidates)
			continue
		rows.append(payload)
		processed += 1
		if processed % chunk == 0 or processed == total_candidates:
			if check_active:
				check_active()
			if on_progress:
				on_progress("resolving", processed, total_candidates)

	if python_sort:
		rows = service._sort_payloads(rows, sort_by, sort_order)
	if on_stage:
		on_stage("resolved", {"rows": len(rows)})
	return rows
