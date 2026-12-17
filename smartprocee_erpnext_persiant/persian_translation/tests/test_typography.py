"""Focused tests for simple typography settings in Font Manager."""

import json
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.config import clear_site_config_cache
from frappe.installer import update_site_config
from frappe.tests import IntegrationTestCase

from smartprocee_erpnext_persiant.persian_translation.system_font import storage, typography
from smartprocee_erpnext_persiant.persian_translation.system_font.service import (
	list_font_families,
	reset_typography_settings,
	save_typography_settings,
)
from smartprocee_erpnext_persiant.persian_translation.tests.helpers import rule_selectors

FAMILY = "Persian Font Family"
APP = "smartprocee_erpnext_persiant"
JS_PATH = "persian_translation/page/persian_system_font_manager/persian_system_font_manager.js"
TYPOGRAPHY_CSS_PATH = ("public", "files", storage.TYPOGRAPHY_CSS)


def _refresh_conf():
	clear_site_config_cache()
	frappe.local.conf = frappe.get_site_config()


class TypographyCase(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		self.addCleanup(frappe.set_user, "Administrator")
		self._before_css = list(frappe.conf.get("app_include_css") or [])
		self._before_settings = frappe.conf.get(typography.SETTINGS_KEY)
		self._before_typo = Path(frappe.get_site_path(*TYPOGRAPHY_CSS_PATH)).read_text(encoding="utf-8") if Path(
			frappe.get_site_path(*TYPOGRAPHY_CSS_PATH)
		).exists() else None
		self._families = []
		self.addCleanup(self._restore)

	def _restore(self):
		for name in self._families:
			if frappe.db.exists(FAMILY, name):
				frappe.db.set_value(FAMILY, name, "is_active", 0, update_modified=False)
				frappe.delete_doc(
					FAMILY,
					name,
					force=1,
					ignore_permissions=True,
					flags={"persian_skip_restore_point": True},
				)
		path = Path(frappe.get_site_path(*TYPOGRAPHY_CSS_PATH))
		if self._before_typo is None:
			if path.exists():
				path.unlink()
		else:
			path.write_text(self._before_typo, encoding="utf-8")
		update_site_config("app_include_css", self._before_css)
		if self._before_settings is None:
			update_site_config(typography.SETTINGS_KEY, "None")
		else:
			update_site_config(typography.SETTINGS_KEY, self._before_settings)
		_refresh_conf()

	def _family(self, name="PTM Typography Sans", weights=(400, 700)):
		doc = frappe.new_doc(FAMILY)
		doc.family_name = name
		doc.css_family = f"Persianizer {name}"
		doc.source = "Uploaded"
		doc.is_active = 0
		for weight in weights:
			doc.append(
				"faces",
				{
					"original_filename": f"{name}-{weight}.woff2",
					"file_url": f"/files/persian-font-{weight}-{name.replace(' ', '-')}.woff2",
					"font_format": "WOFF2",
					"css_weight": weight,
					"font_style": "normal",
					"font_stretch": "normal",
					"enabled": 1,
				},
			)
		doc.insert(ignore_permissions=True)
		self._families.append(doc.name)
		return doc.name

	def test_default_settings_preserve_current_appearance(self):
		self.assertEqual(typography.render_typography_css({}, {}), "")
		self.assertEqual(typography.saved_settings(), {})
		self.assertFalse(any(storage.TYPOGRAPHY_MARKER in str(item) for item in frappe.conf.get("app_include_css") or []))
		payload = list_font_families()["typography"]
		self.assertEqual([group["key"] for group in payload["groups"]], list(typography.GROUP_KEYS))
		self.assertEqual(len(payload["groups"]), 10)
		self.assertEqual(payload["settings"], {})
		self.assertEqual(payload["size_min"], 8)
		self.assertEqual(payload["size_max"], 32)

	def test_family_size_weight_and_scope(self):
		family = self._family()
		result = save_typography_settings(
			json.dumps(
				{
					"page_title": {
						"font_family": family,
						"font_size": "24",
						"font_weight": "700",
					}
				}
			)
		)
		self.assertEqual(
			result["settings"]["page_title"],
			{"font_family": family, "font_size": 24, "font_weight": 700},
		)
		css = typography.read_typography_css()
		self.assertIn('@font-face {', css)
		self.assertIn("font-weight: 400;", css)
		self.assertIn("font-weight: 700;", css)
		self.assertIn('--pt-page-title-font-family: "Persianizer PTM Typography Sans"', css)
		self.assertIn("--pt-page-title-font-size: 24px;", css)
		self.assertIn("--pt-page-title-font-weight: 700;", css)
		self.assertIn(
			'html[lang="fa"] .page-head .navbar-breadcrumbs li:last-child .es-breadcrumbs__label',
			css,
		)
		self.assertIn("font-size: var(--pt-page-title-font-size) !important;", css)
		self.assertIn("font-weight: var(--pt-page-title-font-weight) !important;", css)
		for selector in rule_selectors(css):
			self.assertTrue(selector.startswith('html[lang="fa"]'), selector)
		self.assertNotIn('html[lang="en"]', css)
		self.assertNotIn("@media print", css)
		self.assertNotIn("direction:", css)

	def test_independent_groups_and_row_reset(self):
		family_one = self._family("PTM Typography One", (400, 700))
		family_two = self._family("PTM Typography Two", (400, 700))
		save_typography_settings(
			{
				"field_label": {"font_size": 18},
				"table_row": {"font_family": family_two, "font_weight": 700},
			}
		)
		css = typography.read_typography_css()
		self.assertIn("--pt-field-label-font-size: 18px;", css)
		self.assertNotIn("--pt-field-label-font-family", css)
		self.assertIn("--pt-table-row-font-family", css)
		self.assertNotIn("--pt-table-row-font-size", css)
		self.assertIn(".control-label", css)
		self.assertIn(".list-row-container .list-row", css)

		# Clearing one row only removes that row's overrides.
		result = save_typography_settings({"table_row": {"font_family": family_two, "font_weight": 700}})
		self.assertEqual(set(result["settings"]), {"table_row"})
		css = typography.read_typography_css()
		self.assertNotIn("--pt-field-label-font-size", css)
		self.assertNotIn("--pt-general-text", css)
		self.assertNotIn(family_one, css)

	def test_save_reload_and_reset_all(self):
		family = self._family()
		before_css = list(frappe.conf.get("app_include_css") or [])
		save_typography_settings({"button": {"font_family": family, "font_size": 14, "font_weight": 700}})
		_refresh_conf()
		self.assertEqual(
			typography.saved_settings(),
			{"button": {"font_family": family, "font_size": 14, "font_weight": 700}},
		)
		self.assertEqual(
			list_font_families()["typography"]["settings"],
			{"button": {"font_family": family, "font_size": 14, "font_weight": 700}},
		)
		first_url = next(
			item for item in frappe.conf.get("app_include_css") or [] if storage.TYPOGRAPHY_MARKER in str(item)
		)
		save_typography_settings({"button": {"font_size": 15}})
		second_url = next(
			item for item in frappe.conf.get("app_include_css") or [] if storage.TYPOGRAPHY_MARKER in str(item)
		)
		self.assertNotEqual(first_url, second_url)
		self.assertIn("--pt-button-font-size: 15px;", typography.read_typography_css())

		reset_typography_settings()
		_refresh_conf()
		self.assertEqual(typography.saved_settings(), {})
		self.assertEqual(list_font_families()["typography"]["settings"], {})
		self.assertIsNone(typography.read_typography_css())
		self.assertEqual(list(frappe.conf.get("app_include_css") or []), before_css)

	def test_invalid_input_is_rejected(self):
		family_regular_only = self._family("PTM Regular Only", (400,))
		bad_inputs = (
			"not-json",
			"[]",
			{"unknown_group": {"font_size": 14}},
			{"field_label": {"unknown_field": 1}},
			{"field_label": {"font_family": "missing-family"}},
			{"field_label": {"font_family": "x; html { color: red }"}},
			{"field_label": {"font_size": 7}},
			{"field_label": {"font_size": 33}},
			{"field_label": {"font_size": "12.5"}},
			{"field_label": {"font_size": "abc"}},
			{"field_label": {"font_weight": 450}},
			{"field_label": {"font_weight": "heavy"}},
			{"field_label": {"font_family": family_regular_only, "font_weight": 700}},
		)
		for value in bad_inputs:
			with self.subTest(value=value):
				with self.assertRaises(frappe.ValidationError):
					typography.validate_settings(value)
				with self.assertRaises(frappe.ValidationError):
					save_typography_settings(value)
		self.assertEqual(typography.saved_settings(), {})

	def test_permissions(self):
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			list_font_families()
		with self.assertRaises(frappe.PermissionError):
			save_typography_settings("{}")
		with self.assertRaises(frappe.PermissionError):
			reset_typography_settings()
		frappe.set_user("Administrator")
		with patch("frappe.get_roles", return_value=[]):
			with self.assertRaises(frappe.PermissionError):
				save_typography_settings("{}")
			with self.assertRaises(frappe.PermissionError):
				reset_typography_settings()

	def test_selector_contract_and_active_font_ordering(self):
		all_selectors = {selector for group in typography.GROUPS for selector in group["selectors"]}
		for expected in (
			".page-head .navbar-breadcrumbs li:last-child .es-breadcrumbs__label",
			".modal-title",
			".section-head",
			".control-label",
			".frappe-control .control-input .form-control",
			".list-row-container .list-row",
			".form-grid .grid-row .data-row",
			".datatable .dt-scrollable .dt-row .dt-cell",
			".list-row-head",
			".grid-heading-row .grid-static-col",
			".datatable .dt-cell--header .dt-cell__content",
			".btn:not(.icon-btn)",
			".es-button:not([data-icon-button='true'])",
			".es-menu__item",
			".dropdown-menu",
			".body-sidebar .standard-sidebar-item",
			".body-sidebar .sidebar-item-label",
			".help-box",
			".form-section-description",
			".form-column-description",
		):
			self.assertIn(expected, all_selectors)
		for forbidden in ("code", "pre", "kbd", ".ace_editor", "canvas", "svg", "*"):
			self.assertFalse(any(forbidden in selector for selector in all_selectors), forbidden)

		family = self._family()
		before_css = list(frappe.conf.get("app_include_css") or [])
		try:
			update_site_config("app_include_css", ["/files/persian-font-active.css?v=test"])
			_refresh_conf()
			save_typography_settings({"field_value": {"font_family": family}})
			items = list(frappe.conf.get("app_include_css") or [])
			active_index = next(i for i, item in enumerate(items) if storage.MARKER in str(item))
			typography_index = next(i for i, item in enumerate(items) if storage.TYPOGRAPHY_MARKER in str(item))
			self.assertLess(active_index, typography_index)
		finally:
			update_site_config("app_include_css", before_css)
			_refresh_conf()

	def test_frontend_contract_has_live_preview_without_observers(self):
		source = (Path(frappe.get_app_path(APP)) / JS_PATH).read_text(encoding="utf-8")
		for text in (
			"تنظیمات تایپوگرافی",
			"عنصر رابط",
			"خانواده فونت",
			"اندازه فونت (px)",
			"وزن فونت",
			"پیش‌نمایش",
			"بازنشانی",
			"ذخیره تنظیمات",
			"بازنشانی همه به پیش‌فرض",
			"save_typography_settings",
			"reset_typography_settings",
			"psf-typography-preview",
		):
			self.assertIn(text, source)
		self.assertNotIn("MutationObserver", source)
		self.assertNotIn("setInterval", source)
		self.assertNotIn("requestAnimationFrame", source)
