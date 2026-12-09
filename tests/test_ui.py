"""Static UI contract checks, without a browser or third-party dependencies."""
from html.parser import HTMLParser
from pathlib import Path
import re
import unittest

from app import DEFAULTS

ROOT = Path(__file__).resolve().parents[1]


class InterfaceParser(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.elements = []
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))

    handle_startendtag = handle_starttag


class InterfaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (ROOT / "web" / "index.html").read_text()
        cls.script = "".join((ROOT / "web" / name).read_text() for name in ("app.js", "features.js", "projects.js"))
        cls.css = (ROOT / "web" / "style.css").read_text()
        cls.elements = InterfaceParser(cls.html).elements
        cls.ids = {attrs["id"] for _, attrs in cls.elements if "id" in attrs}

    def test_light_web_and_native_appearance(self):
        self.assertTrue(any(tag == "meta" and attrs.get("name") == "color-scheme"
                            and attrs.get("content") == "light" for tag, attrs in self.elements))
        self.assertIn("color-scheme: light;", self.css)
        self.assertIn("NSAppearance(named: .aqua)", (ROOT / "native" / "OfflineAI.swift").read_text())

    def test_no_promotional_panels_or_composer_toolbar(self):
        removed = {"welcome", "thinking-toggle", "connection-status"}
        self.assertFalse(removed & self.ids)
        classes = {name for _, attrs in self.elements for name in attrs.get("class", "").split()}
        self.assertFalse(classes & {"suggestions", "brand", "profile", "privacy-card", "composer-footer"})

    def test_core_chat_controls_remain(self):
        required = {"chat-list", "new-chat", "toggle-sidebar", "model-picker", "model-name",
                    "prompt", "send", "attach", "file-input", "messages", "settings-dialog"}
        self.assertTrue(required <= self.ids, required - self.ids)

    def test_settings_footer_is_accessible_and_uses_the_existing_dialog(self):
        buttons = [attrs for tag, attrs in self.elements if tag == "button" and attrs.get("id") == "settings-button"]
        self.assertEqual(len(buttons), 1)
        self.assertEqual(buttons[0]["aria-label"], "Settings")
        self.assertEqual(buttons[0]["aria-haspopup"], "dialog")
        self.assertEqual(buttons[0]["aria-controls"], "settings-dialog")
        self.assertIn('"model-picker", "setup-open", "settings-button"', self.script)
        self.assertIn("body.sidebar-hidden .sidebar-settings-label", self.css)
        self.assertIn("body.sidebar-visible .sidebar-settings-label", self.css)

    def test_settings_have_separate_accessible_sections(self):
        tabs = [attrs for tag, attrs in self.elements if attrs.get("role") == "tab" and "data-settings-tab" in attrs]
        self.assertEqual([attrs["data-settings-tab"] for attrs in tabs],
                         ["models", "chat", "agent", "media", "voice", "downloads", "system"])
        panels = {attrs["id"]: attrs for _, attrs in self.elements if attrs.get("role") == "tabpanel"}
        for tab in tabs:
            self.assertIn(tab["aria-controls"], panels)
            self.assertEqual(panels[tab["aria-controls"]]["aria-labelledby"], tab["id"])
        self.assertEqual(sum(tab["aria-selected"] == "true" for tab in tabs), 1)
        form = next(attrs for tag, attrs in self.elements if attrs.get("id") == "settings-form")
        self.assertIn("novalidate", form)
        self.assertIn("features.revealSetting(invalid)", self.script)

    def test_project_features_are_in_one_dialog_and_queue_stays_explicit(self):
        tabs = [attrs for _, attrs in self.elements if "data-project-tab" in attrs]
        self.assertEqual([tab["data-project-tab"] for tab in tabs], ["files", "checks", "queue", "checkpoints"])
        self.assertEqual(sum(tab["aria-selected"] == "true" for tab in tabs), 1)
        self.assertTrue({"open-project", "project-dialog", "project-reveal", "stop", "send", "chat-search", "file-preview"} <= self.ids)
        self.assertNotIn("queue-followup", self.ids)
        self.assertFalse({"project-context", "project-summary", "project-layout", "project-tree"} & self.ids)
        self.assertNotIn("projects.decorate", self.script)
        self.assertIn("Commands are never replayed automatically".lower(), self.html.lower())

    def test_collapsed_sidebar_has_a_decorative_rail_and_shared_control_alignment(self):
        rail = [attrs for _, attrs in self.elements if attrs.get("id") == "sidebar-rail"]
        create = [attrs for tag, attrs in self.elements if tag == "button" and attrs.get("id") == "rail-new-chat"]
        self.assertEqual(len(rail), 1)
        self.assertEqual(rail[0]["aria-hidden"], "true")
        self.assertNotIn("tabindex", rail[0])
        self.assertEqual(len(create), 1)
        self.assertEqual(create[0]["aria-label"], "New chat")
        self.assertIn('$("#rail-new-chat").addEventListener("click", newChat)', self.script)
        self.assertIn('$("#rail-new-chat").disabled = $("#new-chat").disabled;', self.script)
        self.assertIn("--sidebar-control-left:", self.css)
        self.assertIn("body.sidebar-hidden .sidebar-rail { display: block; }", self.css)
        self.assertIn("body.sidebar-hidden #toggle-sidebar { position: fixed;", self.css)
        self.assertIn("body.sidebar-hidden #rail-new-chat { display: inline-flex; }", self.css)
        self.assertIn("body.sidebar-visible #rail-new-chat { display: none; }", self.css)
        self.assertIn("body.sidebar-hidden .sidebar-settings { left: var(--sidebar-control-left);", self.css)

    def test_new_features_stay_in_compact_controls_and_settings(self):
        required = {"mode", "microphone", "local-models", "media-settings"}
        self.assertTrue(required <= self.ids)
        self.assertFalse({"workflow", "approval-panel"} & self.ids)
        self.assertNotIn('name="agent_workflow"', self.html)
        self.assertNotIn("Approve once", self.script)
        self.assertNotIn("webkitSpeechRecognition", self.script)
        self.assertIn("request.requiresOnDeviceRecognition = true",
                      (ROOT / "native" / "OfflineAI.swift").read_text())

    def test_app_logo_is_not_displayed_in_window(self):
        classes = {name for _, attrs in self.elements for name in attrs.get("class", "").split()}
        self.assertNotIn("app-icon", classes)
        self.assertNotIn(".app-icon", self.css)
        self.assertFalse(any(attrs.get("role") == "img" and attrs.get("aria-label") == "Offline AI"
                             for _, attrs in self.elements))

    def test_literal_javascript_id_selectors_exist(self):
        referenced = set(re.findall(r'\$\("#([\w-]+)"\)', self.script))
        self.assertTrue(referenced <= self.ids, referenced - self.ids)

    def test_all_model_settings_remain_editable(self):
        names = {attrs.get("name") for tag, attrs in self.elements if tag in ("input", "select", "textarea")}
        self.assertTrue(set(DEFAULTS) <= names, set(DEFAULTS) - names)

    def test_all_used_icons_exist(self):
        references = {attrs["href"][1:] for tag, attrs in self.elements
                      if tag == "use" and attrs.get("href", "").startswith("#")}
        references.update("i-" + name for name in re.findall(r'(?:icon|iconButton)\("([\w-]+)"', self.script))
        self.assertTrue(references <= self.ids, references - self.ids)


if __name__ == "__main__":
    unittest.main()
