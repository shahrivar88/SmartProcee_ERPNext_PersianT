"""Source ownership of catalogue rows.

The public fa.csv may only carry rows whose source text is owned by an app in
CATALOGUE_OWNERS. Ownership is proven from the owner's own package only:
its upstream POT, its quoted source literals, then its upstream PO files.
Site data and other installed apps are never evidence.
"""

import importlib.util
import json
import re
from dataclasses import dataclass
from pathlib import Path

CATALOGUE_OWNERS = ("frappe", "erpnext")
SOURCE_SUFFIXES = {".py", ".js", ".ts", ".vue", ".json", ".html", ".csv"}
SKIPPED_DIRS = {"node_modules", "dist", "__pycache__", ".git", "locale", "translations"}
LITERAL_RE = re.compile(r'"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'|`(?:[^`\\]|\\.)*`')


@dataclass(frozen=True)
class Evidence:
	owner: str
	kind: str
	path: str


@dataclass(frozen=True)
class HistoricalSource:
	"""One exact source string that a catalogue owner shipped in older versions.

	The installed package is always checked first. This record is a fallback
	only for a string removed or reworded in a later supported release; it
	documents the owner, source file, version span, replacement text and the
	upstream commits that prove the history.
	"""

	owner: str
	path: str
	introduced: str
	removed: str
	replacement: str
	evidence: str


HISTORICAL_SOURCES = {
	(
		"<strong>Total qty</strong> of the rows (<strong>{0}</strong>) does not match the "
		"<strong>Qty to Fetch</strong> (<strong>{1}</strong>). Qty of the item will be changed "
		"to <strong>{0}</strong>. Are you sure want to proceed?",
		"",
	): HistoricalSource(
		owner="erpnext",
		path="erpnext/public/js/utils/serial_no_batch_selector.js",
		introduced="v16.33.0 (commit 4f3ffd3820, 2026-08-13)",
		removed="v16.60.0 (commit ba2f2d9c9b, 2026-11-12; present through v16.55.0)",
		replacement=(
			"<strong>Total qty</strong> of the rows (<strong>{0}</strong>) does not match the "
			"<strong>Item Qty</strong> (<strong>{1}</strong>). Qty of the item will be changed "
			"to <strong>{0}</strong>. Are you sure want to proceed?"
		),
		evidence="https://github.com/frappe/erpnext/commit/ba2f2d9c9bd389c2276df9dc2dad912a6522e940",
	),
	(
		"Row #{0}: FG / Semi FG Item is required for the operation {1} as "
		"'Track Semi Finished Goods' is enabled.",
		"",
	): HistoricalSource(
		owner="erpnext",
		path="erpnext/manufacturing/doctype/bom/bom.py",
		introduced="v16.32.0 (commit 3497a6a6bf87, 2026-08-08)",
		removed="v16.52.1 (commit 60593e117ace, 2026-10-19)",
		replacement=(
			"{0}: choose the Output Item, that is the item this step makes. "
			"(also: {0}: this is the Last Step, so its Output Item must be {1}.)"
		),
		evidence="https://github.com/frappe/erpnext/commit/60593e117acede02385424f41d1230f84cac6060",
	),
	(
		"Row #{0}: The operation {1} has 'Is Final Finished Good' checked, so its "
		"FG / Semi FG Item must be {2}.",
		"",
	): HistoricalSource(
		owner="erpnext",
		path="erpnext/manufacturing/doctype/bom/bom.py",
		introduced="v16.32.0 (commit 3497a6a6bf87, 2026-08-08)",
		removed="v16.52.1 (commit 60593e117ace, 2026-10-19)",
		replacement=(
			"{0}: this is the Last Step, so its Output Item must be {1}. "
			"(also: Tick Last Step on the step that makes {0}. Its Output Item must be {0}.)"
		),
		evidence="https://github.com/frappe/erpnext/commit/60593e117acede02385424f41d1230f84cac6060",
	),
}


class OwnershipIndex:
	"""Answers which catalogue owner, if any, ships a (source, context) identity."""

	_shared = None

	def __init__(self, roots: dict[str, Path]):
		self.roots = roots
		self._cache = {}

	@classmethod
	def for_catalogue_owners(cls) -> "OwnershipIndex":
		if cls._shared is None:
			cls._shared = cls(owner_roots())
		return cls._shared

	def owner_of(self, source: str, context: str = "") -> Evidence | None:
		context = context or ""
		return (
			self._from_messages("pot", source, context)
			or self._from_literals(source, context)
			or self._from_messages("po", source, context)
			or self._from_history(source, context)
		)

	def _from_history(self, source: str, context: str) -> Evidence | None:
		entry = HISTORICAL_SOURCES.get((source, context))
		if entry is None or entry.owner not in CATALOGUE_OWNERS:
			return None
		return Evidence(
			entry.owner,
			"version_history",
			f"{entry.path} ({entry.introduced} .. {entry.removed})",
		)

	def _from_messages(self, kind, source, context):
		for owner, entries in self._load(kind).items():
			found = entries.get((source, context or None))
			if found is None and not context:
				found = entries.get((source, ANY_CONTEXT))
			if found is not None:
				return Evidence(owner, kind, found)
		return None

	def _from_literals(self, source, context):
		for owner, literals in self._load("source").items():
			paths = literals.get(source)
			if paths and context:
				paths = paths & literals.get(context, set())
			if paths:
				return Evidence(owner, "source", sorted(paths)[0])
		return None

	def _load(self, kind):
		if kind not in self._cache:
			reader = {"pot": _read_pot, "po": _read_po_files, "source": _read_literals}[kind]
			self._cache[kind] = {owner: reader(root) for owner, root in self.roots.items()}
		return self._cache[kind]


ANY_CONTEXT = "\x00any"


def owner_roots() -> dict[str, Path]:
	roots = {}
	for owner in CATALOGUE_OWNERS:
		spec = importlib.util.find_spec(owner)
		if spec and spec.origin:
			roots[owner] = Path(spec.origin).parent
	return roots


def _read_pot(root: Path) -> dict:
	path = root / "locale" / "main.pot"
	return _read_messages(path, root.parent) if path.exists() else {}


def _read_po_files(root: Path) -> dict:
	entries = {}
	for path in sorted((root / "locale").glob("*.po")):
		for key, found in _read_messages(path, root.parent).items():
			entries.setdefault(key, found)
	return entries


def _read_messages(path: Path, app_root: Path) -> dict:
	"""Map active (msgid, msgctxt) pairs of a PO/POT file to their source references."""
	entries = {}
	label = str(path.relative_to(app_root))
	refs, context, msgid, field = [], None, None, None
	with path.open(encoding="utf-8") as handle:
		for line in handle:
			line = line.strip()
			if not line:
				refs, context, msgid, field = [], None, None, None
			elif line.startswith("#:"):
				refs.extend(line[2:].split())
			elif line.startswith("msgctxt "):
				context, field = _po_string(line[8:]), "msgctxt"
			elif line.startswith("msgid "):
				msgid, field = _po_string(line[6:]), "msgid"
			elif line.startswith('"') and field == "msgid":
				msgid += _po_string(line)
			elif line.startswith('"') and field == "msgctxt":
				context += _po_string(line)
			elif line.startswith(("msgid_plural", "msgstr")) and field:
				if msgid:
					found = f"{label} ({' '.join(refs[:2])})"
					entries.setdefault((msgid, context or None), found)
					entries.setdefault((msgid, ANY_CONTEXT), found)
				field = None
	return entries


def _read_literals(root: Path) -> dict[str, set[str]]:
	"""Map every quoted string literal in the owner's source files to its paths."""
	literals = {}
	app_root = root.parent
	for path in root.rglob("*"):
		if path.suffix not in SOURCE_SUFFIXES or not path.is_file():
			continue
		if SKIPPED_DIRS & set(path.relative_to(root).parts):
			continue
		try:
			text = path.read_text(encoding="utf-8")
		except (OSError, UnicodeDecodeError):
			continue
		relative = str(path.relative_to(app_root))
		for match in LITERAL_RE.finditer(text):
			value = _decode_literal(match.group(0))
			if value:
				literals.setdefault(value, set()).add(relative)
	return literals


def _po_string(token: str) -> str:
	token = token.strip()
	if len(token) < 2 or token[0] != '"' or token[-1] != '"':
		return ""
	try:
		return json.loads(token)
	except ValueError:
		return token[1:-1]


def _decode_literal(token: str) -> str:
	if token.startswith('"'):
		try:
			return json.loads(token)
		except ValueError:
			pass
	inner = token[1:-1]
	return (
		inner.replace("\\'", "'").replace('\\"', '"').replace("\\`", "`").replace("\\n", "\n").replace("\\\\", "\\")
	)
