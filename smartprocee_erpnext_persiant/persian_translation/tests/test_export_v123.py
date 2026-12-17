"""Regression tests for the v1.2.3 export lifecycle, pipeline and retention."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from openpyxl import load_workbook

from smartprocee_erpnext_persiant.persian_translation import excel_io, export_engine, operations, ownership, service
from smartprocee_erpnext_persiant.persian_translation.excel_io import build_workbook, read_workbook
from smartprocee_erpnext_persiant.persian_translation.identity import translation_identity
from smartprocee_erpnext_persiant.persian_translation.tests.helpers import MARKER

OPERATION = operations.OPERATION
TEST_APP = "ptm_export_test_app"
OTHER_APP = "ptm_export_test_other"


class ExportCase(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.tracked_operations = []
		self.created_users = []
		self._recover_patcher = patch.object(operations, "recover_abandoned", return_value=[])
		self._recover_patcher.start()
		self.addCleanup(self._recover_patcher.stop)
		self.cleanup_marker_data()
		self.addCleanup(self.cleanup_all)

	def track_operation(self, name):
		self.tracked_operations.append(name)
		return name

	def cleanup_marker_data(self):
		for app in (TEST_APP, OTHER_APP):
			if frappe.db.table_exists(service.SOURCE_DOCTYPE):
				frappe.db.delete(service.SOURCE_DOCTYPE, {"app": app})
		for field in ("source_text", "translated_text"):
			for name in frappe.get_all(
				"Translation",
				filters={"language": "fa", field: ["like", f"{MARKER}%"]},
				pluck="name",
				limit_page_length=0,
			):
				frappe.delete_doc("Translation", name, force=1, ignore_permissions=True)
		for name in frappe.get_all(
			ownership.DOCTYPE,
			filters={"source_text": ["like", f"{MARKER}%"]},
			pluck="name",
			limit_page_length=0,
		):
			frappe.delete_doc(ownership.DOCTYPE, name, force=1, ignore_permissions=True)
		service.clear_translation_caches()
		frappe.db.commit()

	def cleanup_all(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		for name in self.tracked_operations:
			if not frappe.db.exists(OPERATION, name):
				continue
			try:
				operations._delete_operation_files(name)
			except Exception:
				frappe.db.rollback()
			if frappe.db.exists(OPERATION, name):
				frappe.delete_doc(OPERATION, name, force=1, ignore_permissions=True)
		self.cleanup_marker_data()
		for email in reversed(self.created_users):
			if frappe.db.exists("User", email):
				frappe.delete_doc("User", email, force=1, ignore_permissions=True)
		frappe.db.commit()

	def create_user(self):
		email = f"ptm.export.{frappe.generate_hash(length=8)}@example.com"
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": "PTM Export",
				"last_name": "Tester",
				"send_welcome_email": 0,
				"user_type": "System User",
			}
		).insert(ignore_permissions=True)
		user.add_roles("System Manager")
		self.created_users.append(email)
		return email

	def add_source(self, app, source, context="", source_path=""):
		return frappe.get_doc(
			{
				"doctype": service.SOURCE_DOCTYPE,
				"app": app,
				"module": "Test",
				"source_path": source_path,
				"source_text": source,
				"context": context,
			}
		).insert()

	def translate(self, source, translated, context=""):
		service.save_translations(
			[
				{
					"source_text": source,
					"context": context,
					"translated_text": translated,
				}
			]
		)
		frappe.db.commit()

	def _seed_one(self, suffix="A"):
		self.add_source(TEST_APP, f"{MARKER} LIFE {suffix}", context="")
		self.translate(f"{MARKER} LIFE {suffix}", f"زندگی {suffix}")
		frappe.db.commit()

	def run_export(self, *, cleanup=True, **filters):
		queued = operations.start_export(**filters)
		name = self.track_operation(queued["name"])
		if cleanup:
			with patch.object(operations, "_cleanup_expired_exports"):
				operations.run_operation(name)
		else:
			operations.run_operation(name)
		return operations.get_operation(name)

	def single_export_file_names(self, operation_name):
		files = frappe.db.sql(
			"select file_name from `tabFile` where file_name like %s",
			(f"persian-translations-{operation_name}%",),
			pluck=True,
		)
		return sorted(set(files))


class TestExportEngineCorrectness(ExportCase):
	def _seed(self):
		self.add_source(TEST_APP, f"{MARKER} EXPORT Alpha", context="ctx-a")
		self.add_source(TEST_APP, f"{MARKER} EXPORT beta", context="")
		self.add_source(TEST_APP, f"{MARKER} EXPORT Alpha", context="")
		self.add_source(TEST_APP, f"{MARKER} EXPORT طولانی " + "x" * 200, context="")
		self.add_source(OTHER_APP, f"{MARKER} EXPORT دیگر", context="")
		self.translate(f"{MARKER} EXPORT Alpha", "آلفا", context="ctx-a")
		self.translate(f"{MARKER} EXPORT beta", "بتا", context="")

	def _grid_rows(self, **filters):
		rows = []
		start = 0
		while True:
			batch = service.get_rows(start=start, page_length=100, **filters)
			rows.extend(batch["rows"])
			start += 100
			if start >= batch["total"] or not batch["rows"]:
				break
		return rows

	def test_empty_dataset_produces_an_empty_workbook(self):
		rows = export_engine.collect_rows(app="ptm_export_missing_app")
		self.assertEqual(rows, [])
		book = load_workbook(BytesIO(build_workbook(rows)), read_only=True)
		try:
			self.assertEqual(book.sheetnames, [excel_io.OTHER_SHEET])
		finally:
			book.close()

	def test_export_matches_grid_for_every_filter_and_sort(self):
		self._seed()
		cases = [
			dict(app=TEST_APP),
			dict(search="EXPORT"),
			dict(app=TEST_APP, search="beta"),
			dict(app=TEST_APP, status="translated"),
			dict(app=TEST_APP, status="untranslated"),
			dict(app=TEST_APP, status="changed"),
			dict(app=TEST_APP, kind="فیلد"),
			dict(app=TEST_APP, sort_by="source_text", sort_order="asc"),
			dict(app=TEST_APP, sort_by="source_text", sort_order="desc"),
			dict(app=TEST_APP, sort_by="app", sort_order="desc"),
			dict(app=TEST_APP, sort_by="translation", sort_order="asc"),
			dict(app=TEST_APP, sort_by="status", sort_order="asc"),
			dict(app=OTHER_APP, sort_by="kind", sort_order="asc"),
			dict(app=TEST_APP, search="alpha", sort_by="location", sort_order="asc"),
			dict(app=TEST_APP, search="%", sort_by="translation", sort_order="desc"),
		]
		for filters in cases:
			with self.subTest(filters=filters):
				expected = self._grid_rows(**filters)
				exported = export_engine.collect_rows(**filters)
				self.assertEqual([row["name"] for row in exported], [row["name"] for row in expected])
				self.assertEqual(
					[(row["context"], row["current_translation"], row["identity"], row["status"]) for row in exported],
					[
						(row["context"], row["current_translation"], row["identity"], row["status"])
						for row in expected
					],
				)

	def test_context_precedence_and_case_distinct_sources_are_preserved(self):
		self.add_source(TEST_APP, f"{MARKER} Case Text", context="")
		self.add_source(TEST_APP, f"{MARKER} case Text", context="")
		self.add_source(TEST_APP, f"{MARKER} Context Text", context="Sales Invoice")
		self.add_source(TEST_APP, f"{MARKER} Context Text", context="")
		self.translate(f"{MARKER} Context Text", "عمومی", context="")
		self.translate(f"{MARKER} Context Text", "فاکتور", context="Sales Invoice")
		self.add_source(TEST_APP, f"{MARKER} Case Text", context="Sales Invoice")
		rows = export_engine.collect_rows(app=TEST_APP, search="Context Text")
		values = {(row["source_text"], row["context"]): row["current_translation"] for row in rows}
		self.assertEqual(values[(f"{MARKER} Context Text", "Sales Invoice")], "فاکتور")
		self.assertEqual(values[(f"{MARKER} Context Text", "")], "عمومی")
		case_rows = export_engine.collect_rows(app=TEST_APP, search="Case Text")
		self.assertEqual(len(case_rows), 3)
		self.assertEqual(
			{row["source_text"] for row in case_rows},
			{f"{MARKER} Case Text", f"{MARKER} case Text"},
		)
		self.assertEqual(
			{row["context"] for row in case_rows if row["source_text"] == f"{MARKER} Case Text"},
			{"", "Sales Invoice"},
		)

	def test_export_progress_is_bounded_and_ends(self):
		self._seed()
		events = []
		rows = export_engine.collect_rows(
			app=TEST_APP,
			progress_every=1,
			on_stage=lambda stage, info: events.append(("stage", stage)),
			on_progress=lambda stage, processed, total: events.append(("progress", stage, processed, total)),
		)
		self.assertTrue(rows)
		self.assertEqual(events[0], ("stage", "reading"))
		self.assertEqual(events[-1], ("stage", "resolved"))
		last_progress = [event for event in events if event[0] == "progress"][-1]
		self.assertEqual(last_progress[2], last_progress[3])

	def test_cancellation_callback_stops_the_pipeline(self):
		self._seed()
		with self.assertRaises(RuntimeError):
			export_engine.collect_rows(
				app=TEST_APP,
				progress_every=1,
				check_active=lambda: (_ for _ in ()).throw(RuntimeError("cancelled")),
			)


class TestWorkbookV123(ExportCase):
	def _row(self, app, text, translation="", context=""):
		return {
			"app": app,
			"module": "Test",
			"source_path": "",
			"source_text": text,
			"context": context,
			"current_translation": translation,
			"identity": translation_identity(text, context),
			"kind": "فیلد",
			"location": "Sales Invoice.customer",
		}

	def test_workbook_features_round_trip_and_formula_text_stays_text(self):
		rows = [
			self._row("erpnext", "=SUM(1,2)", "=SUM(1,2)"),
			self._row("frappe", "سلام دنیا", "سلام دنیا", context="Button"),
		]
		payload = build_workbook(rows)
		book = load_workbook(BytesIO(payload))
		self.assertEqual(book.sheetnames, ["frappe", "erpnext"])
		self.assertEqual(book["erpnext"].freeze_panes, "A2")
		self.assertEqual(book["erpnext"].column_dimensions["A"].width, excel_io.WIDTHS[0])
		self.assertEqual(book["erpnext"]["A1"].value, excel_io.HEADERS[0])
		self.assertEqual(book["erpnext"]["D2"].value, "=SUM(1,2)")
		self.assertEqual(book["erpnext"]["D2"].data_type, "s")
		read = read_workbook(BytesIO(payload))
		self.assertEqual(len(read), 2)
		self.assertEqual(next(row for row in read if row["source_text"] == "=SUM(1,2)")["source_text"], "=SUM(1,2)")

	def test_empty_workbook_is_deterministic(self):
		self.assertEqual(build_workbook([]), build_workbook([]))

	def test_workbook_30k_synthetic_rows(self):
		rows = [
			self._row(
				"frappe" if index % 2 else "erpnext",
				f"{MARKER} row {index} — متن فارسی {index}",
				f"ترجمهٔ {index}",
			)
			for index in range(30000)
		]
		payload = build_workbook(rows)
		read = read_workbook(BytesIO(payload))
		self.assertEqual(len(read), 30000)
		self.assertEqual({row["sheet"] for row in read}, {"frappe", "erpnext"})

	def test_workbook_100k_synthetic_rows(self):
		rows = [
			self._row(
				"frappe" if index % 3 else "erpnext",
				f"{MARKER} bulk {index}",
				f"انبوه {index}",
			)
			for index in range(100000)
		]
		payload = build_workbook(rows)
		read = read_workbook(BytesIO(payload))
		self.assertEqual(len(read), 100000)


class TestExportLifecycleV123(ExportCase):
	def test_successful_export_creates_one_private_file_and_download_works(self):
		self._seed_one()
		done = self.run_export(app=TEST_APP)
		self.assertEqual(done["status"], "Completed")
		self.assertTrue(done["file_available"])
		self.assertGreater(done["file_size"], 0)
		self.assertTrue(done["file_url"].startswith("/private/files/"))
		self.assertEqual(done["stage"], "completed")
		file_names = self.single_export_file_names(done["name"])
		self.assertEqual(len(file_names), 1)
		file_doc = frappe.get_doc("File", frappe.db.get_value("File", {"file_url": done["file_url"]}))
		self.assertEqual(file_doc.owner, done["owner"])
		self.assertEqual(file_doc.is_private, 1)
		self.assertFalse(file_doc.attached_to_doctype)
		self.assertTrue(Path(file_doc.get_full_path()).is_file())
		service.download_export(done["name"])
		content = frappe.response.get("filecontent") or b""
		self.assertEqual(content[:2], b"PK")
		self.assertEqual(len(read_workbook(BytesIO(content))), 1)

	def test_starting_a_new_export_does_not_touch_previous_file(self):
		self._seed_one("A")
		self.add_source(TEST_APP, f"{MARKER} LIFE B", context="")
		self.translate(f"{MARKER} LIFE B", "زندگی B")
		first = self.run_export(app=TEST_APP, search="LIFE A")
		queued = operations.start_export(app=TEST_APP, search="LIFE B")
		self.track_operation(queued["name"])
		self.assertEqual(queued["status"], "Queued")
		first_again = operations.get_operation(first["name"])
		self.assertEqual(first_again["status"], "Completed")
		self.assertTrue(first_again["file_available"])
		self.assertTrue(first_again["file_url"])
		self.assertTrue(Path(operations.export_file_path(first_again["file_url"])).is_file())
		with patch.object(operations, "_cleanup_expired_exports"):
			operations.run_operation(queued["name"])

	def test_failed_export_leaves_previous_export_available(self):
		self._seed_one("A")
		first = self.run_export(app=TEST_APP, search="LIFE A")
		with patch("smartprocee_erpnext_persiant.persian_translation.excel_io.build_workbook", side_effect=RuntimeError("boom")):
			with patch.object(operations, "_cleanup_expired_exports"):
				queued = operations.start_export(app=TEST_APP, search="LIFE A")
				self.track_operation(queued["name"])
				operations.run_operation(queued["name"])
		failed = operations.get_operation(queued["name"])
		self.assertEqual(failed["status"], "Failed")
		self.assertEqual(failed["stage"], "failed")
		self.assertTrue(failed["summary"])
		previous = operations.get_operation(first["name"])
		self.assertTrue(previous["file_available"])
		self.assertTrue(Path(operations.export_file_path(previous["file_url"])).is_file())

	def test_cancelled_export_leaves_previous_export_available(self):
		self._seed_one("A")
		first = self.run_export(app=TEST_APP, search="LIFE A")
		queued = operations.start_export(app=TEST_APP, search="LIFE A")
		self.track_operation(queued["name"])
		frappe.db.set_value(OPERATION, queued["name"], "cancel_requested", 1, update_modified=False)
		frappe.db.commit()
		with patch.object(operations, "_cleanup_expired_exports"):
			operations.run_operation(queued["name"])
		cancelled = operations.get_operation(queued["name"])
		self.assertEqual(cancelled["status"], "Cancelled")
		self.assertFalse(cancelled["file_url"])
		previous = operations.get_operation(first["name"])
		self.assertTrue(previous["file_available"])
		self.assertTrue(Path(operations.export_file_path(previous["file_url"])).is_file())

	def test_cancellation_during_workbook_build_finishes_cancelled(self):
		self._seed_one("A")
		first = self.run_export(app=TEST_APP, search="LIFE A")
		queued = operations.start_export(app=TEST_APP, search="LIFE A")
		self.track_operation(queued["name"])

		def cancel_now(rows):
			frappe.db.set_value(OPERATION, queued["name"], "cancel_requested", 1, update_modified=False)
			frappe.db.commit()
			return b"PK"

		with patch("smartprocee_erpnext_persiant.persian_translation.excel_io.build_workbook", side_effect=cancel_now):
			with patch.object(operations, "_cleanup_expired_exports"):
				operations.run_operation(queued["name"])
		result = operations.get_operation(queued["name"])
		self.assertEqual(result["status"], "Cancelled")
		self.assertEqual(result["stage"], "cancelled")
		self.assertFalse(result["file_url"])
		self.assertFalse(result["detail"].get("file_record"))
		self.assertTrue(operations.get_operation(first["name"])["file_available"])

	def test_download_and_cleanup_respect_per_operation_lock(self):
		self._seed_one("A")
		done = self.run_export(app=TEST_APP, search="LIFE A")
		with patch.object(operations, "EXPORT_LOCK_WAIT", 0.2):
			with operations.export_operation_lock(done["name"]):
				with self.assertRaises(frappe.ValidationError):
					operations._delete_operation_files(done["name"])
				with self.assertRaises(frappe.ValidationError):
					service.download_export(done["name"])
		still = operations.get_operation(done["name"])
		self.assertTrue(still["file_available"])
		self.assertTrue(Path(operations.export_file_path(still["file_url"])).is_file())

	def test_verification_failure_rolls_back_new_file_and_keeps_previous(self):
		self._seed_one("A")
		first = self.run_export(app=TEST_APP, search="LIFE A")
		before_files = set(
			frappe.get_all(
				"File",
				filters={"file_name": ["like", "persian-translations-PTOP-%"]},
				pluck="name",
				limit_page_length=0,
			)
		)
		queued = operations.start_export(app=TEST_APP, search="LIFE A")
		self.track_operation(queued["name"])
		with patch.object(operations, "_verify_export_file", side_effect=RuntimeError("verify failed")):
			with patch.object(operations, "_cleanup_expired_exports"):
				operations.run_operation(queued["name"])
		failed = operations.get_operation(queued["name"])
		self.assertEqual(failed["status"], "Failed")
		self.assertEqual(failed["stage"], "failed")
		self.assertFalse(failed["file_url"])
		self.assertFalse(failed["detail"].get("file_record"))
		after_files = set(
			frappe.get_all(
				"File",
				filters={"file_name": ["like", "persian-translations-PTOP-%"]},
				pluck="name",
				limit_page_length=0,
			)
		)
		self.assertEqual(after_files, before_files)
		root = Path(frappe.get_site_path("private", "files"))
		self.assertEqual(list(root.glob(f"persian-translations-{queued['name']}*.xlsx")), [])
		self.assertTrue(operations.get_operation(first["name"])["file_available"])

	def test_shared_content_file_survives_deleting_one_export(self):
		self._seed_one("A")
		first = self.run_export(app=TEST_APP, search="LIFE A")
		second = self.run_export(app=TEST_APP, search="LIFE A")
		self.assertTrue(first["file_available"])
		self.assertTrue(second["file_available"])
		path = operations.export_file_path(second["file_url"])
		self.assertTrue(path and path.is_file())
		operations._delete_operation_files(first["name"])
		self.assertTrue(operations.get_operation(second["name"])["file_available"])
		self.assertTrue(path.is_file())

	def test_file_persistence_failure_leaves_no_new_file(self):
		self._seed_one("A")
		first = self.run_export(app=TEST_APP, search="LIFE A")
		before = set(
			frappe.get_all(
				"File",
				filters={"file_name": ["like", "persian-translations-PTOP-%"]},
				pluck="name",
				limit_page_length=0,
			)
		)
		with patch.object(operations, "_create_export_file", side_effect=RuntimeError("disk full")):
			with patch.object(operations, "_cleanup_expired_exports"):
				queued = operations.start_export(app=TEST_APP, search="LIFE A")
				self.track_operation(queued["name"])
				operations.run_operation(queued["name"])
		failed = operations.get_operation(queued["name"])
		self.assertEqual(failed["status"], "Failed")
		self.assertFalse(failed["file_url"])
		after = set(
			frappe.get_all(
				"File",
				filters={"file_name": ["like", "persian-translations-PTOP-%"]},
				pluck="name",
				limit_page_length=0,
			)
		)
		self.assertEqual(after, before)
		self.assertTrue(operations.get_operation(first["name"])["file_available"])

	def test_retention_keeps_latest_three_and_preserves_operation_history(self):
		user = self.create_user()
		frappe.set_user(user)
		try:
			names = []
			for index in range(4):
				self.add_source(TEST_APP, f"{MARKER} RET {index}", context="")
				self.translate(f"{MARKER} RET {index}", f"نگهداری {index}")
				frappe.db.commit()
				result = self.run_export(cleanup=False, app=TEST_APP, search=f"RET {index}")
				self.assertEqual(result["status"], "Completed")
				self.assertTrue(result["file_available"])
				names.append(result["name"])
			states = [operations.get_operation(name) for name in names]
			self.assertTrue(states[0]["file_available"] is False)
			self.assertEqual(states[0]["status"], "Completed")
			self.assertFalse(states[0]["file_url"])
			self.assertTrue(frappe.db.exists(OPERATION, names[0]))
			for state in states[1:]:
				self.assertTrue(state["file_available"], state["name"])
				self.assertTrue(state["file_url"])
				self.assertTrue(Path(operations.export_file_path(state["file_url"])).is_file())
			history = operations.list_operations(limit=20, kind="excel_export")
			self.assertEqual({row["name"] for row in history} & set(names), set(names))
		finally:
			frappe.set_user("Administrator")

	def test_retention_is_isolated_per_user(self):
		user = self.create_user()
		self._seed_one("ADMIN")
		admin_export = self.run_export(app=TEST_APP, search="LIFE ADMIN")
		self.assertTrue(admin_export["file_available"])
		frappe.set_user(user)
		try:
			for index in range(4):
				self.add_source(TEST_APP, f"{MARKER} ISO {index}", context="")
				self.translate(f"{MARKER} ISO {index}", f"جداسازی {index}")
				frappe.db.commit()
				self.run_export(cleanup=False, app=TEST_APP, search=f"ISO {index}")
		finally:
			frappe.set_user("Administrator")
		admin_state = operations.get_operation(admin_export["name"])
		self.assertTrue(admin_state["file_available"])
		self.assertTrue(Path(operations.export_file_path(admin_state["file_url"])).is_file())

	def test_profile_stage_and_cleanup_failure_are_reported_not_hidden(self):
		self._seed_one("A")
		done = self.run_export(app=TEST_APP, search="LIFE A")
		op_doc = frappe.get_doc(OPERATION, done["name"])
		file_name = operations._operation_file_records(op_doc).pop()
		with patch("frappe.delete_doc", side_effect=RuntimeError("locked")):
			with self.assertRaises(RuntimeError):
				operations._delete_operation_files(done["name"])
		still = operations.get_operation(done["name"])
		self.assertEqual(still["file_url"], done["file_url"])
		self.assertTrue(still["file_available"])
		self.assertTrue(frappe.db.exists("File", file_name))


class TestExportSecurityV123(ExportCase):
	def test_missing_physical_file_is_controlled_and_not_presented_as_ready(self):
		self.add_source(TEST_APP, f"{MARKER} GONE", context="")
		done = self.run_export(app=TEST_APP)
		path = operations.export_file_path(done["file_url"])
		path.unlink()
		state = operations.get_operation(done["name"])
		self.assertEqual(state["status"], "Completed")
		self.assertFalse(state["file_available"])
		with self.assertRaises(frappe.ValidationError):
			service.download_export(done["name"])

	def test_export_file_path_rejects_traversal_and_public_paths(self):
		self.assertIsNone(operations.export_file_path("/files/x.xlsx"))
		self.assertIsNone(operations.export_file_path("/private/files/../public/files/x.xlsx"))
		self.assertIsNone(operations.export_file_path("/private/files/a/../../../../etc/passwd"))
		self.assertIsNone(operations.export_file_path("/private/files/x.txt"))
		self.assertIsNone(operations.export_file_path(""))

	def test_other_system_manager_history_hides_another_users_exports(self):
		self._seed_one("A")
		done = self.run_export(app=TEST_APP)
		other = self.create_user()
		frappe.set_user(other)
		try:
			history = operations.list_operations(limit=20, kind="excel_export")
			self.assertNotIn(done["name"], {row["name"] for row in history})
			hidden = operations.summarize(done["name"])
			self.assertFalse(hidden["file_url"])
			self.assertFalse(hidden["file_available"])
			with self.assertRaises(frappe.PermissionError):
				service.download_export(done["name"])
		finally:
			frappe.set_user("Administrator")

	def test_shared_or_unrelated_attached_file_is_not_deleted(self):
		self._seed_one("A")
		done = self.run_export(app=TEST_APP)
		op_doc = frappe.get_doc(OPERATION, done["name"])
		file_name = operations._operation_file_records(op_doc).pop()
		file_doc = frappe.get_doc("File", file_name)
		note = frappe.get_doc({"doctype": "ToDo", "description": f"{MARKER} attachment owner"}).insert()
		self.addCleanup(
			lambda: (
				frappe.set_user("Administrator"),
				frappe.db.exists("File", file_name)
				and frappe.delete_doc("File", file_name, force=1, ignore_permissions=True),
				frappe.db.exists("ToDo", note.name)
				and frappe.delete_doc("ToDo", note.name, force=1, ignore_permissions=True),
				frappe.db.commit(),
			)
		)
		file_doc.attached_to_doctype = "ToDo"
		file_doc.attached_to_name = note.name
		file_doc.save(ignore_permissions=True)
		frappe.db.commit()
		self.assertEqual(operations._delete_operation_files(done["name"]), 0)
		self.assertTrue(frappe.db.exists("File", file_name))


class TestExportFrontendContract(ExportCase):
	def _source(self):
		return Path(
			frappe.get_app_path(
				"smartprocee_erpnext_persiant",
				"persian_translation",
				"page",
				"persian_translation_manager",
				"persian_translation_manager.js",
			)
		).read_text(encoding="utf-8")

	def test_download_does_not_use_popup_and_auto_download_is_deduplicated(self):
		source = self._source()
		self.assertNotIn("window.open", source)
		self.assertIn("sessionStorage", source)
		self.assertIn("EXPORT_AUTO_DOWNLOAD_PREFIX", source)
		self.assertIn("operation.file_available !== true", source)
		self.assertIn("دانلود آخرین خروجی", source)
		self.assertIn("تاریخچهٔ خروجی‌های اکسل", source)

	def test_polling_has_bounded_retry_backoff_and_error_ui(self):
		source = self._source()
		self.assertIn("MAX_POLL_FAILURES", source)
		self.assertIn("POLL_BACKOFF_CAP_MS", source)
		self.assertIn("inFlight", source)
		self.assertIn("تلاش دوباره برای دریافت وضعیت", source)
		self.assertIn("error: (xhr)", source)

	def test_export_stage_labels_exist_in_persian(self):
		source = self._source()
		for stage in ("queued", "reading", "resolving", "building", "saving", "verifying", "completed"):
			self.assertIn(f"{stage}:", source)
		self.assertIn("فایل این خروجی دیگر در دسترس نیست", source)
