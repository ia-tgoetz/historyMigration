"""Static reference check for the HistoryMigration Perspective project.

Reports references that do not resolve:
	- binding paths and expression references to /root/... and ../... components
	- getChild("X") / getSibling("X") names that no component in the view has
	- view.params.X / view.custom.X references to properties the view does not declare
	- embedded view, popup and flex-repeater paths that are not a view folder
	- named-query paths (bindings and scripts) that are not a query folder
	- message handlers with no sender, and messages sent with no handler (views and library)
	- component names that are not PascalCase or contain spaces (style guide)
	- hard-coded hex colours

Usage: python tests/static/checkRefs.py [projectDir]   (exit code 1 when anything is reported)
"""
import json
import os
import re
import sys

PROJECT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "..",
	"gateway-data", "histcentral83", "projects", "HistoryMigration")
VIEWS = os.path.join(PROJECT, "com.inductiveautomation.perspective", "views")
QUERIES = os.path.join(PROJECT, "ignition", "named-query")
LIBRARY = os.path.join(PROJECT, "ignition", "script-python")
PAGE_CONFIG = os.path.join(PROJECT, "com.inductiveautomation.perspective", "page-config", "config.json")

problems = []


def report(view, message):
	problems.append("%s: %s" % (view, message))


def viewPaths():
	found = {}
	for folder, _, files in os.walk(VIEWS):
		if "view.json" in files:
			found[os.path.relpath(folder, VIEWS).replace(os.sep, "/")] = os.path.join(folder, "view.json")
	return found


def queryPaths():
	found = set()
	for folder, _, files in os.walk(QUERIES):
		if "query.sql" in files:
			found.add(os.path.relpath(folder, QUERIES).replace(os.sep, "/"))
	return found


def walkComponents(component, path, out):
	name = component.get("meta", {}).get("name", "")
	here = path + [name]
	out.append((here, component))
	for child in component.get("children", []):
		walkComponents(child, here, out)


def strings(node, where=""):
	"""Yield (where, string) for every string in a JSON tree."""
	if isinstance(node, dict):
		for key, value in node.items():
			for item in strings(value, where + "/" + key):
				yield item
	elif isinstance(node, list):
		for index, value in enumerate(node):
			for item in strings(value, "%s[%d]" % (where, index)):
				yield item
	elif isinstance(node, str):
		yield where, node


def resolve(componentPath, reference, byPath):
	"""Resolve a /root/... or ../... reference; return True when the component exists."""
	reference = re.split(r"[.:]props|[.:]custom|[.:]meta|[.:]position|\.params", reference)[0]
	if reference.startswith("/root"):
		target = ["root"] + [part for part in reference[len("/root"):].split("/") if part]
	elif reference.startswith(".."):
		# ".." is the parent container ("../X" is a sibling); each extra dot climbs one more level
		target = list(componentPath)
		for part in reference.split("/"):
			if part and set(part) == set("."):
				target = target[:len(target) - (len(part) - 1)]
			elif part:
				target.append(part)
	else:
		return True
	return tuple(target) in byPath


PASCAL = re.compile(r"^[A-Z][A-Za-z0-9]*$")
HEX = re.compile(r"#[0-9A-Fa-f]{3,8}\b")


def checkView(name, filePath, views, queries, handlers, senders):
	view = json.load(open(filePath, encoding="utf-8"))
	components = []
	walkComponents(view["root"], [], components)
	byPath = dict((tuple(path), component) for path, component in components)
	names = set(path[-1] for path, _ in components)
	declared = {"params": set(view.get("params", {}).keys()), "custom": set(view.get("custom", {}).keys())}
	for key in view.get("propConfig", {}).keys():
		kind, _, rest = key.partition(".")
		if kind in declared:
			declared[kind].add(rest.split(".")[0].split("[")[0])

	for path, component in components:
		label = "/".join(path)
		if path != ["root"] and not PASCAL.match(path[-1]):
			report(name, "component name not PascalCase: %s" % label)
		for where, text in strings(component):
			if where.startswith("/children"):
				continue
			for match in HEX.finditer(text):
				if "#" in text and not text.strip().startswith("#") or re.match(r"^#[0-9A-Fa-f]{3,8}$", text.strip()):
					report(name, "hard-coded colour %s at %s%s" % (match.group(0), label, where))
			# Property binding paths
			if where.endswith("/binding/config/path") or where.endswith("/config/path"):
				if (text.startswith("/root") or text.startswith("..")) and not resolve(path, text, byPath):
					report(name, "binding path does not resolve: %s at %s%s" % (text, label, where))
			# Expression references
			for reference in re.findall(r"\{((?:/root|\.\.)[^}]*)\}", text):
				if not resolve(path, reference, byPath):
					report(name, "expression ref does not resolve: {%s} at %s%s" % (reference, label, where))
			for kind in ("params", "custom"):
				for prop in re.findall(r"view\.%s\.([A-Za-z_][A-Za-z0-9_]*)" % kind, text):
					if prop not in declared[kind]:
						report(name, "view.%s.%s is not declared (at %s%s)" % (kind, prop, label, where))
			for child in re.findall(r"get(?:Child|Sibling)\(\s*[\"']([^\"']+)[\"']\s*\)", text):
				if child not in names and child != "root":
					report(name, "getChild/getSibling(%r) matches no component (at %s%s)" % (child, label, where))
			# Embedded views, popups, repeaters
			isIcon = component.get("type") == "ia.display.icon"
			if (where.endswith("/props/path") and not isIcon) or where.endswith("/viewPath"):
				if text and "/" in text and text not in views:
					report(name, "view path does not exist: %s at %s%s" % (text, label, where))
			for popupView in re.findall(r"view\s*=\s*[\"']([^\"']+)[\"']", text):
				if popupView not in views:
					report(name, "popup view does not exist: %s at %s%s" % (popupView, label, where))
			# Named queries
			if where.endswith("/queryPath") and text not in queries:
				report(name, "named query does not exist: %s at %s%s" % (text, label, where))
			for query in re.findall(r"[\"'](Exchange/HistoryMigration/[A-Za-z0-9_/]+)[\"']", text):
				if query not in queries and query not in views:
					report(name, "named query or view does not exist: %s at %s%s" % (query, label, where))
			for message in re.findall(r"sendMessage\(\s*[\"']([^\"']+)[\"']", text):
				senders.setdefault(message, []).append("%s %s" % (name, label))
			# Templates/ConfirmAction sends the messageType its caller passes in the popup params
			for message in re.findall(r"[\"']messageType[\"']\s*:\s*[\"'](exchange\.historyMigration\.[A-Za-z.]+)[\"']", text):
				senders.setdefault(message, []).append("%s %s (via ConfirmAction)" % (name, label))
		for handler in component.get("scripts", {}).get("messageHandlers", []):
			handlers.setdefault(handler.get("messageType"), []).append("%s %s" % (name, label))
	# View-level properties (params/custom bindings)
	for key, config in view.get("propConfig", {}).items():
		for where, text in strings(config):
			for reference in re.findall(r"\{((?:/root)[^}]*)\}", text):
				if not resolve(["root"], reference, byPath):
					report(name, "view %s expression ref does not resolve: {%s}" % (key, reference))
			if where.endswith("/config/path") and text.startswith("/root") and not resolve(["root"], text, byPath):
				report(name, "view %s binding path does not resolve: %s" % (key, text))


def main():
	views = viewPaths()
	queries = set("Exchange/" + path.split("Exchange/", 1)[-1] if path.startswith("Exchange") else path for path in queryPaths())
	handlers = {}
	senders = {}
	for name in sorted(views):
		checkView(name, views[name], views, queries, handlers, senders)
	for folder, _, files in os.walk(LIBRARY):
		for fileName in files:
			if fileName != "code.py":
				continue
			text = open(os.path.join(folder, fileName), encoding="utf-8").read()
			module = os.path.relpath(folder, LIBRARY).replace(os.sep, ".")
			for message in re.findall(r"sendMessage\(\s*[\"']([^\"']+)[\"']", text):
				senders.setdefault(message, []).append("library " + module)
			for constant, value in re.findall(r"^([A-Z_]+)\s*=\s*\"(exchange\.historyMigration\.[A-Za-z.]+)\"", text, re.M):
				if "sendMessage(%s" % constant in text.replace(" ", ""):
					senders.setdefault(value, []).append("library " + module)
	for message, places in sorted(handlers.items()):
		if message not in senders:
			problems.append("handler %r has no sender (%s)" % (message, ", ".join(places)))
		if not str(message).startswith("exchange.historyMigration."):
			problems.append("handler name not namespaced: %r (%s)" % (message, ", ".join(places)))
	for message, places in sorted(senders.items()):
		if message not in handlers:
			problems.append("message %r is sent but has no handler (%s)" % (message, ", ".join(places)))
	pageConfig = json.load(open(PAGE_CONFIG, encoding="utf-8"))
	for _, path in strings(pageConfig):
		if path.startswith("Exchange/") and path not in views:
			problems.append("page-config view does not exist: %s" % path)
	for line in problems:
		print(line)
	print("%d problem(s)" % len(problems))
	return 1 if problems else 0


if __name__ == "__main__":
	sys.exit(main())
