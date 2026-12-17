"""Simple site-wide typography settings for the Persian Desk.

Settings are stored in ``site_config.json`` (no new DocType) and rendered into a
small generated stylesheet linked through the existing ``app_include_css``
mechanism. Rules are scoped to ``html[lang="fa"]`` and only emitted for explicit
overrides, so an unset setting preserves the current appearance.
"""

from __future__ import annotations

import json

import frappe
from frappe.installer import update_site_config

from smartprocee_erpnext_persiant.persian_translation.language import style_scope
from smartprocee_erpnext_persiant.persian_translation.system_font.css import (
	family_faces_and_stack,
)
from smartprocee_erpnext_persiant.persian_translation.system_font.inspect import CSS_WEIGHTS
from smartprocee_erpnext_persiant.persian_translation.system_font.storage import (
	TYPOGRAPHY_MARKER,
	clear_typography_css,
	read_typography_css,
	write_typography_css,
)

FAMILY = "Persian Font Family"
SETTINGS_KEY = "persian_typography_settings"
MIN_SIZE = 8
MAX_SIZE = 32
FIELDS = ("font_family", "font_size", "font_weight")

# A small set of verified Frappe 16 Desk selectors. Monospace/code editors,
# charts, icon-only controls and print/PDF selectors are intentionally absent.
GROUPS = (
	{
		"key": "general_text",
		"label": "متن عمومی",
		"sample": "متن عمومی نمونه ۱۲۳",
		"selectors": ("body",),
	},
	{
		"key": "page_title",
		"label": "عنوان صفحه‌ها",
		"sample": "عنوان صفحه",
		"selectors": (
			".page-head .navbar-breadcrumbs li:last-child .es-breadcrumbs__label",
			".form-title-text",
			".modal-title",
		),
	},
	{
		"key": "section_title",
		"label": "عنوان بخش‌ها",
		"sample": "عنوان بخش",
		"selectors": (".section-head",),
	},
	{
		"key": "field_label",
		"label": "برچسب فیلدها",
		"sample": "برچسب فیلد",
		"selectors": (".control-label",),
	},
	{
		"key": "field_value",
		"label": "مقدار فیلدها",
		"sample": "مقدار فیلد",
		"selectors": (
			".frappe-control .control-input .form-control",
			".frappe-control .control-input .input-with-feedback",
			".frappe-control .control-value",
			".frappe-control .like-disabled-input",
		),
	},
	{
		"key": "table_row",
		"label": "ردیف‌های جدول و فهرست",
		"sample": "ردیف جدول ۱۲۳",
		"selectors": (
			".list-row-container .list-row",
			".form-grid .grid-row .data-row",
			".datatable .dt-scrollable .dt-row .dt-cell",
			".table tbody td",
		),
	},
	{
		"key": "table_header",
		"label": "سرستون‌های جدول",
		"sample": "سرستون جدول",
		"selectors": (
			".list-row-head",
			".grid-heading-row .grid-static-col",
			".datatable .dt-cell--header .dt-cell__content",
			".table thead th",
		),
	},
	{
		"key": "button",
		"label": "دکمه‌ها",
		"sample": "دکمه ذخیره",
		"selectors": (
			".btn:not(.icon-btn)",
			".es-button:not([data-icon-button='true'])",
		),
	},
	{
		"key": "menu_sidebar",
		"label": "منوها و نوار کناری",
		"sample": "منوی کناری",
		"selectors": (
			".es-menu__item",
			".es-menu__label",
			".dropdown-menu",
			".dropdown-item",
			".body-sidebar .standard-sidebar-item",
			".body-sidebar .sidebar-item-label",
			".sidebar-panel .sidebar-item-label",
		),
	},
	{
		"key": "description_help",
		"label": "توضیحات و متن راهنما",
		"sample": "متن توضیحات و راهنما",
		"selectors": (
			".help-box",
			".form-section-description",
			".form-column-description",
		),
	},
)
GROUP_KEYS = tuple(group["key"] for group in GROUPS)


def _parse(raw):
	if isinstance(raw, str):
		try:
			raw = json.loads(raw) if raw.strip() else {}
		except (TypeError, ValueError):
			frappe.throw("تنظیمات تایپوگرافی معتبر نیست.", frappe.ValidationError)
	return raw


def _parse_positive_int(value, label):
	if value in (None, ""):
		return None
	if isinstance(value, bool):
		frappe.throw(f"{label} باید یک عدد صحیح باشد.", frappe.ValidationError)
	if isinstance(value, int):
		return value
	text = str(value).strip()
	if not text.isdigit():
		frappe.throw(f"{label} باید یک عدد صحیح باشد.", frappe.ValidationError)
	return int(text)


def _family_records() -> dict[str, dict]:
	records = {}
	rows = frappe.get_all(
		FAMILY,
		fields=["name"],
		order_by="source asc, creation desc",
		limit_page_length=0,
	)
	for row in rows:
		doc = frappe.get_doc(FAMILY, row.name)
		faces = [face.as_dict() for face in doc.faces]
		enabled = [face for face in faces if face.get("enabled")]
		normal = [
			int(face["css_weight"])
			for face in enabled
			if (face.get("font_style") or "normal") == "normal"
			and (face.get("font_stretch") or "normal") == "normal"
		]
		if not normal:
			normal = [int(face["css_weight"]) for face in enabled]
		records[doc.name] = {
			"name": doc.name,
			"family_name": doc.family_name,
			"css_family": doc.css_family,
			"is_active": bool(doc.is_active),
			"faces": faces,
			"weights": sorted(set(normal)),
		}
	return records


def _clean_saved(raw) -> dict:
	raw = _parse(raw)
	if not isinstance(raw, dict):
		return {}
	cleaned = {}
	for key in GROUP_KEYS:
		entry = raw.get(key)
		if not isinstance(entry, dict):
			continue
		value = {}
		if isinstance(entry.get("font_family"), str) and entry["font_family"]:
			value["font_family"] = entry["font_family"]
		if isinstance(entry.get("font_size"), int) and not isinstance(entry.get("font_size"), bool):
			value["font_size"] = entry["font_size"]
		if isinstance(entry.get("font_weight"), int) and not isinstance(entry.get("font_weight"), bool):
			value["font_weight"] = entry["font_weight"]
		if value:
			cleaned[key] = value
	return cleaned


def saved_settings() -> dict:
	return _clean_saved(frappe.conf.get(SETTINGS_KEY) or {})


def payload() -> dict:
	families = _family_records()
	return {
		"groups": [
			{"key": group["key"], "label": group["label"], "sample": group["sample"]}
			for group in GROUPS
		],
		"settings": saved_settings(),
		"families": [
			{
				"name": family["name"],
				"family_name": family["family_name"],
				"css_family": family["css_family"] or family["family_name"],
				"is_active": family["is_active"],
				"weights": family["weights"],
			}
			for family in families.values()
		],
		"weights": list(CSS_WEIGHTS),
		"size_min": MIN_SIZE,
		"size_max": MAX_SIZE,
	}


def validate_settings(raw) -> dict:
	raw = _parse(raw)
	if raw in (None, ""):
		return {}
	if not isinstance(raw, dict):
		frappe.throw("تنظیمات تایپوگرافی معتبر نیست.", frappe.ValidationError)
	unknown = set(raw) - set(GROUP_KEYS)
	if unknown:
		frappe.throw("گروه تنظیمات تایپوگرافی نامعتبر است.", frappe.ValidationError)
	families = _family_records()
	normalized = {}
	for group in GROUPS:
		key = group["key"]
		entry = raw.get(key)
		if entry in (None, ""):
			continue
		if not isinstance(entry, dict):
			frappe.throw(f"تنظیمات «{group['label']}» معتبر نیست.", frappe.ValidationError)
		if set(entry) - set(FIELDS):
			frappe.throw("فیلد تنظیمات تایپوگرافی نامعتبر است.", frappe.ValidationError)

		family = entry.get("font_family")
		if family in (None, ""):
			family = None
		elif not isinstance(family, str) or family not in families:
			frappe.throw("خانواده فونت انتخاب‌شده ثبت نشده است.", frappe.ValidationError)
		elif not families[family]["weights"]:
			frappe.throw("خانواده فونت انتخاب‌شده هیچ فایل فعالی ندارد.", frappe.ValidationError)

		size = _parse_positive_int(entry.get("font_size"), "اندازه فونت")
		if size is not None and not (MIN_SIZE <= size <= MAX_SIZE):
			frappe.throw(
				f"اندازه فونت باید بین {MIN_SIZE} تا {MAX_SIZE} پیکسل باشد.",
				frappe.ValidationError,
			)

		weight = _parse_positive_int(entry.get("font_weight"), "وزن فونت")
		if weight is not None and weight not in CSS_WEIGHTS:
			frappe.throw("وزن فونت انتخاب‌شده پشتیبانی نمی‌شود.", frappe.ValidationError)
		if family and weight is not None and weight not in families[family]["weights"]:
			frappe.throw(
				f"وزن {weight} برای خانواده «{families[family]['family_name']}» در دسترس نیست.",
				frappe.ValidationError,
			)

		value = {}
		if family:
			value["font_family"] = family
		if size is not None:
			value["font_size"] = size
		if weight is not None:
			value["font_weight"] = weight
		if value:
			normalized[key] = value
	return normalized


def render_typography_css(settings: dict, families: dict[str, dict]) -> str:
	settings = settings or {}
	if not settings:
		return ""
	scope = style_scope()
	face_blocks = []
	stacks = {}
	variables = []
	rules = []
	for group in GROUPS:
		entry = settings.get(group["key"]) or {}
		if not entry:
			continue
		declarations = []
		var_prefix = f"--pt-{group['key'].replace('_', '-')}"
		family = entry.get("font_family")
		if family:
			family_record = families.get(family)
			if not family_record:
				raise ValueError("unknown font family")
			if family not in stacks:
				faces_css, stack = family_faces_and_stack(
					family_record["family_name"], family_record["faces"]
				)
				face_blocks.append(faces_css)
				stacks[family] = stack
			var = f"{var_prefix}-font-family"
			variables.append(f"\t{var}: {stacks[family]};")
			declarations.append(f"font-family: var({var}) !important;")
		if entry.get("font_size"):
			var = f"{var_prefix}-font-size"
			variables.append(f"\t{var}: {int(entry['font_size'])}px;")
			declarations.append(f"font-size: var({var}) !important;")
		if entry.get("font_weight"):
			var = f"{var_prefix}-font-weight"
			variables.append(f"\t{var}: {int(entry['font_weight'])};")
			declarations.append(f"font-weight: var({var}) !important;")
		if not declarations:
			continue
		head = ",\n".join(f"{scope} {selector}" for selector in group["selectors"])
		rules.append(f"{head} {{\n\t" + "\n\t".join(declarations) + "\n}")
	if not rules:
		return ""
	var_block = f"{scope} {{\n" + "\n".join(variables) + "\n}"
	return "\n\n".join([*face_blocks, var_block, *rules]) + "\n"


def _save_css(settings: dict) -> str:
	if not settings:
		clear_typography_css()
		return ""
	css = render_typography_css(settings, _family_records())
	if not css:
		clear_typography_css()
		return ""
	write_typography_css(css)
	return css


def save_settings(raw) -> dict:
	settings = validate_settings(raw)
	_save_css(settings)
	update_site_config(SETTINGS_KEY, settings)
	return payload()


def reset_settings() -> dict:
	update_site_config(SETTINGS_KEY, {})
	clear_typography_css()
	return payload()


def refresh_typography_css():
	"""Rebuild the saved typography stylesheet after migrate if it changed."""
	settings = saved_settings()
	if not settings:
		if read_typography_css() is not None or _linked():
			clear_typography_css()
		return
	try:
		css = render_typography_css(settings, _family_records())
	except (KeyError, ValueError):
		return
	if not css:
		clear_typography_css()
		return
	if read_typography_css() != css or not _linked():
		write_typography_css(css)


def _linked() -> bool:
	return any(TYPOGRAPHY_MARKER in str(item) for item in frappe.conf.get("app_include_css") or [])
