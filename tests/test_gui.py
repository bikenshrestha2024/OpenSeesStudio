"""GUI workflow tests (headless, real Qt platform)."""

import os
import sys
import tempfile
import math

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["OPENSEES_STUDIO_IN_PROCESS"] = "1"

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QApplication, QLabel, QMenu, QTableWidget,
                               QTableWidgetItem, QTableWidgetSelectionRange,
                               QToolButton)

app = QApplication.instance() or QApplication([])

from app import dialogs, mainwindow, results as results_mod, steelsections  # noqa: E402
from app.device_dialogs import DeviceDialog  # noqa: E402
from app.mainwindow import (MainWindow, format_selection_tags,  # noqa: E402
                            parse_selection_text)
from app.model import (Project, Section, HingeDefinition, Element, Node,  # noqa: E402
                       default_project)
from app.tables import SupportValueDelegate, TablesDialog  # noqa: E402
from app.toolbar_dialog import ToolbarCustomizeDialog  # noqa: E402
from app.units import UNITS  # noqa: E402
from app.version import APP_VERSION  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(f"  {'PASS' if cond else 'FAIL'}  {name} {detail}")
    if not cond:
        FAILS.append(name)


class StubSig:
    def connect(self, *a):
        pass


class StubResults:
    plotStatic = StubSig()
    plotMode = StubSig()

    def __init__(self, *a, **k):
        pass

    def exec(self):
        return 0


class FakeCount:
    def __init__(self, v):
        self._v = v

    def value(self):
        return self._v


class FakeCheck:
    def __init__(self, v):
        self._v = v

    def isChecked(self):
        return self._v


class FakeCopy:
    def __init__(self, *a, **k):
        self.count = FakeCount(1)
        self.keep_selection = FakeCheck(True)
        self.with_elements = FakeCheck(True)

    def exec(self):
        return 1

    def delta(self):
        return (18000.0, 0.0, 0.0)

    def is_copy(self):
        return True


class FakeMirror:
    previewChanged = StubSig()

    def __init__(self, *a, **k):
        pass

    def exec(self):
        return 1

    def refresh_preview(self):
        pass

    def spec(self):
        return (0, 3000.0, True, True)


class FakeSubdivide:
    def __init__(self, *a, **k):
        pass

    def exec(self):
        return 1

    def spec(self):
        return 4


class FakePushover:
    def __init__(self, project, selected_node=None, *a, **k):
        self.project = project
        project.hinge_defs[1] = HingeDefinition(
            1, "Hinge 1", "Hysteretic", "Hysteretic", 0.1,
            {"fy": 0.235, "b": 0.02, "ductility": 10.0, "pinchX": 0.8,
             "pinchY": 0.8, "damage1": 0.02, "damage2": 0.0, "beta": 0.4})
        for tag, e in project.elements.items():
            if e.kind == "beam" and len(e.nodes) >= 2:
                project.hinge_assignments[tag] = 1

    def exec(self):
        return 1

    def spec(self):
        node = max(self.project.nodes, key=lambda t: self.project.nodes[t].z)
        return {"gravity_case": "DL", "lateral_case": "WIND",
                "control_node": node, "control_dof": 1,
                "target_displacement": 20.0, "steps": 4}


class FakeSupport:
    def __init__(self, project, selected, *a, **k):
        self._target = selected

    def exec(self):
        return 1

    def target(self):
        return self._target

    def support(self):
        return [True] * 6


class FakeNodalLoad:
    def __init__(self, project, selected, *a, **k):
        self._target = selected
        self.case = type("C", (), {"currentText": lambda s: "WIND"})()
        self.replace = FakeCheck(True)

    def exec(self):
        return 1

    def target(self):
        return self._target

    def values(self):
        return [50.0, 0, 0, 0, 0, 0]


class FakeElementLoad:
    def __init__(self, project, selected, *a, **k):
        self._target = selected
        self.case = type("C", (), {"currentText": lambda s: "LL"})()
        self.replace = FakeCheck(False)

    def exec(self):
        return 1

    def target(self):
        return self._target

    def spec(self):
        return {"kind": "uniform", "trapezoid": False, "direction": "Global Z",
                "value": -0.02, "value2": 0.0, "position": 0.5}


print("== window bootstrap ==")
win = MainWindow()
check("default project loads", len(win.project.nodes) == 0)
win.load_example()
check("example frame nodes", len(win.project.nodes) == 24, f"({len(win.project.nodes)})")
check("example frame elements", len(win.project.elements) == 39)
check("example load cases", len(win.project.cases) == 3)

print("== orbit control ==")
vp = win.viewport


def drag(x0, y0, x1, y1, mods=Qt.NoModifier):
    vp.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress, QPointF(x0, y0),
                                   QPointF(x0, y0), Qt.LeftButton, Qt.LeftButton, mods))
    vp.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, QPointF(x1, y1),
                                  QPointF(x1, y1), Qt.NoButton, Qt.LeftButton, mods))
    vp.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease, QPointF(x1, y1),
                                     QPointF(x1, y1), Qt.LeftButton, Qt.NoButton, mods))


yaw0 = vp.camera.yaw
drag(400, 300, 480, 340)
check("plain left-drag does not orbit", abs(vp.camera.yaw - yaw0) < 1e-9,
      f"(dyaw={vp.camera.yaw - yaw0:.5f})")

win.a_orbit.trigger()
check("orbit mode enabled", vp.orbit_mode is True)
yaw1 = vp.camera.yaw
drag(400, 300, 520, 360)
check("orbit drag rotates", abs(vp.camera.yaw - yaw1) > 1e-4,
      f"(dyaw={vp.camera.yaw - yaw1:.4f})")
win.a_orbit.trigger()
check("orbit mode disabled", vp.orbit_mode is False)

yaw2 = vp.camera.yaw
drag(400, 300, 470, 330, Qt.ShiftModifier)
check("Shift+left orbits", abs(vp.camera.yaw - yaw2) > 1e-4,
      f"(dyaw={vp.camera.yaw - yaw2:.4f})")

print("== pan control ==")
target0 = list(vp.camera.target)
win.a_pan.trigger()
check("pan mode enabled", vp.pan_mode is True and not win.a_select.isChecked())
drag(400, 300, 480, 340)
check("pan drag moves the view",
      any(abs(a - b) > 1e-6 for a, b in zip(vp.camera.target, target0)),
      f"(target={vp.camera.target})")
QTest.keyClick(vp, Qt.Key_Escape)
check("Esc exits pan and restores select",
      vp.pan_mode is False and not win.a_pan.isChecked()
      and win.a_select.isChecked())

print("== ribbon ==")
titles = [win.ribbon.tabs.tabText(i) for i in range(win.ribbon.tabs.count())]
check("ribbon tabs", titles == ["View", "Structure", "Node/Element", "Properties",
                                "Boundary", "Load", "Analysis", "Dynamic",
                                "Pushover", "Results", "Tools", "Help"],
      f"({titles})")
check("default ribbon tab", win.ribbon.current_title() == "Structure",
      f"({win.ribbon.current_title()})")
check("ribbon group captions", len(win.ribbon.findChildren(QLabel, "ribbonCaption")) >= 5)
check("ribbon app menu", len(win.ribbon.app_menu.actions()) >= 8)
check("update badge hidden until a newer release is found",
      win.update_button.isHidden(), f"({win.update_button.text()})")
check("update badge sits in the ribbon tab corner",
      win.ribbon.isAncestorOf(win.update_button))
win._show_update("9.9.9", "https://example.com/OpenSeesStudio-Setup.exe")
check("update badge shows a newer release",
      not win.update_button.isHidden() and "9.9.9" in win.update_button.text())
win.update_button.hide()
check("close project in app menu", win.a_close in win.ribbon.app_menu.actions())
check("about shows version", f"Version {APP_VERSION}" in win.about_text())
check("about shows research-use disclaimer",
      "public safety" in win.about_text().lower()
      and "research" in win.about_text().lower())
check("status bar shows research-use notice",
      win.research_label.text() == "RESEARCH USE ONLY")
from app.version import is_newer
check("version comparison", is_newer("v1.0.10", "1.0.9")
      and not is_newer("v1.0.9", "1.0.9"))
check("ribbon actions wired",
      any(b.defaultAction() is win.a_nodes
          for b in win.ribbon.findChildren(QToolButton)))
grid_button = next(b for b in win.ribbon.findChildren(QToolButton)
                   if b.defaultAction() is win.a_grid)
grid_before = win.viewport.show_grid
grid_button.click()
check("ribbon button triggers action", win.viewport.show_grid != grid_before)
grid_button.click()
win.ribbon.set_current("Load")
check("ribbon tab switching", win.ribbon.current_title() == "Load")
win.ribbon.set_current("Structure")
orig_open_tables = win.open_tables
table_tabs = []
win.open_tables = lambda tab=0: table_tabs.append(tab)
for tab_name in ("Node/Element", "Properties", "Boundary", "Load"):
    win.ribbon.set_current(tab_name)
    win.open_tables_for_current_tab()
win.open_tables = orig_open_tables
check("ribbon tables open the relevant tab",
      table_tabs == [2, 4, 1, 7], f"({table_tabs})")
win.ribbon.set_current("Structure")
check("quick access toolbar", win.a_run in win.quick_toolbar.actions())
check("modal removed from horizontal toolbar",
      win.a_modal not in win.quick_toolbar.actions())
check("quick view toolbar", win.a_fit in win.quick_view_toolbar.actions()
      and win.a_orbit in win.quick_view_toolbar.actions())
check("pan control on vertical view toolbar",
      win.a_pan in win.quick_view_toolbar.actions())
check("selection toolbar has cursor and two editable boxes",
      win.a_select in win.selection_toolbar.actions()
      and win.element_combo.isEditable() and win.node_combo.isEditable())
check("quick toolbars are movable and customizable",
      win.quick_toolbar.isMovable() and win.quick_view_toolbar.isMovable()
      and hasattr(win, "_toolbar_catalog"))
tc = ToolbarCustomizeDialog("Toolbar", win._toolbar_catalog,
                            ["a_save", "separator", "a_run"],
                            ["a_save"], win)
check("toolbar customization keeps order",
      tc.selected_keys() == ["a_save", "separator", "a_run"])
tc._reset()
check("toolbar customization reset", tc.selected_keys() == ["a_save"])
tc.close()
view_page = win.ribbon._pages[0]
check("view tab has no deformed button",
      all(b.defaultAction() is not win.a_deformed
          for b in view_page.findChildren(QToolButton)))
check("view tab has no delete/selection actions",
      all(b.defaultAction() not in (win.a_delete, win.a_sel_all, win.a_deselect)
          for b in view_page.findChildren(QToolButton)))
check("clean view moved to vertical sidebar",
      win.a_clean_view in win.quick_view_toolbar.actions()
      and all(b.defaultAction() is not win.a_clean_view
              for b in view_page.findChildren(QToolButton)))
from app.ribbon import RibbonGroup
view_groups = {g.findChild(QLabel, "ribbonCaption").text(): g
               for g in view_page.findChildren(RibbonGroup)}
check("orbit moved under Navigate",
      any(b.defaultAction() is win.a_orbit
          for b in view_groups["Navigate"].findChildren(QToolButton)))
check("pan moved under Navigate",
      any(b.defaultAction() is win.a_pan
          for b in view_groups["Navigate"].findChildren(QToolButton)))
check("display group has two columns of three buttons",
      view_groups["Display"].row.count() == 2
      and len(view_groups["Display"].findChildren(QToolButton)) == 6)
check("display group is compact",
      view_groups["Display"].sizeHint().width() > 90,
      f"({view_groups['Display'].sizeHint().width()} px)")
view_actions = [b.defaultAction() for b in view_page.findChildren(QToolButton)]
check("fit selection moved to View tab", win.a_fit_sel in view_actions)
check("link visibility is in Display", win.a_constraints_visible in view_actions)

print("== selection boxes ==")
check("selection text parses spaces, commas and ranges",
      parse_selection_text("1 2, 4 to 6") == [1, 2, 4, 5, 6])
check("selection text accepts compact ranges",
      parse_selection_text("3to5") == [3, 4, 5])
check("selection text formats compact ranges",
      format_selection_tags({1, 2, 3, 7, 9}) == "1 to 3, 7, 9")
win.element_combo.setEditText("1, 3 to 5")
win._apply_selection_text("element")
check("element box selects listed tags",
      win.viewport.sel_elements == {1, 3, 4, 5},
      f"({sorted(win.viewport.sel_elements)})")
check("element box normalizes its text",
      win.element_combo.currentText() == "1, 3 to 5")
win.node_combo.setEditText("2 4 to 6")
win._apply_selection_text("node")
check("node box selects listed tags",
      win.viewport.sel_nodes == {2, 4, 5, 6},
      f"({sorted(win.viewport.sel_nodes)})")
check("node selection clears the element box",
      win.element_combo.currentText() == "")
win.viewport.select_elements([7, 8, 9])
check("cursor selection fills the element box",
      win.element_combo.currentText() == "7 to 9")
for tag in (1, 2, 3, 4, 5, 6, 7):
    win.element_combo.setEditText(str(tag))
    win._apply_selection_text("element")
check("selection box keeps five history entries",
      [win.element_combo.itemText(i)
       for i in range(win.element_combo.count())] ==
      ["7", "6", "5", "4", "3"])
win.viewport.clear_selection()

boundary_page = win.ribbon._pages[4]
boundary_actions = [b.defaultAction() for b in boundary_page.findChildren(QToolButton)]
check("show supports moved to View tab",
      win.a_supports_visible in view_actions
      and win.a_supports_visible not in boundary_actions)
link_before = win.viewport.show_constraints
win.a_constraints_visible.trigger()
check("link visibility toggles", win.viewport.show_constraints != link_before)
win.a_constraints_visible.trigger()
check("selection moved out of Boundary",
      win.a_sel_all not in boundary_actions and win.a_deselect not in boundary_actions)
help_page = win.ribbon._pages[11]
help_actions = [b.defaultAction() for b in help_page.findChildren(QToolButton)]
check("help tab has quick start, FAQ, about and OpenSees help",
      all(a in help_actions for a in
          (win.a_quick, win.a_faq, win.a_about, win.a_opensees_help)))
check("quick start/about removed from Tools",
      all(a not in [b.defaultAction() for b in win.ribbon._pages[10].findChildren(QToolButton)]
          for a in (win.a_quick, win.a_about)))
structure_page = win.ribbon._pages[1]
structure_actions = [b.defaultAction() for b in structure_page.findChildren(QToolButton)]
check("structure tab has five wizards",
      all(a in structure_actions for a in
          (win.a_wiz_frame2d, win.a_wiz_frame3d, win.a_wiz_truss2d,
           win.a_wiz_truss3d, win.a_wiz_bridge)))
check("example frame moved to Structure tab", win.a_example in structure_actions)
check("example frame removed from Tools",
      win.a_example not in [b.defaultAction()
                            for b in win.ribbon._pages[10].findChildren(QToolButton)])
tools_actions = [b.defaultAction()
                 for b in win.ribbon._pages[10].findChildren(QToolButton)]
load_actions = [b.defaultAction()
                for b in win.ribbon._pages[5].findChildren(QToolButton)]
check("tools tab has section property and moment curvature actions",
      win.a_section_props in tools_actions
      and win.a_moment_curvature in tools_actions)
check("load tab has vehicle, lane and live-load case actions",
      all(a in load_actions for a in
          (win.a_vehicle_def, win.a_lane_def, win.a_live_load)))
check("live-load actions removed from Tools",
      all(a not in tools_actions for a in
          (win.a_vehicle_def, win.a_lane_def, win.a_live_load)))
from app.tools_dialogs import (MomentCurvatureDialog,  # noqa: E402
                               SectionPropertyDialog)
spd = SectionPropertyDialog(win.project)
spd.shape.setCurrentIndex(spd.shape.findData("IShape"))
spd._calculate()
check("section property dialog calculates",
      spd.result is not None and spd.result.A > 0
      and spd.result.J > 0, f"(A={spd.result.A if spd.result else 0:.0f})")
section = spd.result_section()
check("section property transfers strong/weak inertia",
      section is not None and abs(section.Iy - spd.result.Ix) < 1e-6
      and abs(section.Iz - spd.result.Iy) < 1e-6
      and section.shape == "User" and section.catalog == "Custom")
check("section property stores an outline",
      section is not None
      and len(section.outline_outer) == len(spd.result.outers[0]))
spd.close()
win.project.sections[section.tag] = section
section_dialog = dialogs.SectionDialog(win.project, select_tag=section.tag)
mod_ed = section_dialog.create_modify_editor()
check("section dialog selects the transferred custom section",
      section_dialog.current is not None
      and section_dialog.current.tag == section.tag
      and mod_ed is not None and mod_ed.tabs.currentIndex() == 2)
if mod_ed is not None:
    mod_ed.close()
section_dialog.close()
del win.project.sections[section.tag]
mcd = MomentCurvatureDialog(win.project)
mcd._calculate()
check("moment curvature dialog calculates",
      mcd.result is not None and len(mcd.result.strong.moments) > 10)
hinge = mcd.hinge()
check("moment curvature dialog creates a spring hinge",
      hinge is not None and hinge.material == "MomentBackbone"
      and len(hinge.curve) == 3 and hinge.curve[0][1] > 0)
mcd.close()
win.project.hinge_defs[hinge.tag] = hinge
from app.hinges import AssignHingesDialog  # noqa: E402
assign_dialog = AssignHingesDialog(win.project)
check("assign hinges lists moment backbone definitions",
      any(assign_dialog.table.cellWidget(row, 3).findData(hinge.tag) >= 0
          for row in range(assign_dialog.table.rowCount())))
assign_dialog.close()
del win.project.hinge_defs[hinge.tag]
from app.live_load_dialog import LiveLoadDialog  # noqa: E402
lld = LiveLoadDialog(win.project, [])
check("live load dialog reads model spans and CL-625 axles",
      len(lld._spans()) >= 1
      and len(lld.support_x) == len(lld._spans()) + 1
      and len(lld._axles()) == 5
      and lld.truck_model.currentData() == "CL-625"
      and not lld.bcl_subdivision.isEnabled()
      and len(lld.vehicle_diagram.rows) == 5)
check("live load dialog has no manual span table",
      not hasattr(lld, "span_table")
      and lld.support_label.text().startswith("Support x"))
check("CL-625 hides the BCL spacing control",
      lld.bcl_subdivision.isHidden()
      and lld.bcl_label is not None and lld.bcl_label.isHidden())
lld.truck_model.setCurrentIndex(1)
check("BCL-625 shows the BCL spacing control",
      not lld.bcl_subdivision.isHidden()
      and not lld.bcl_label.isHidden())
lld.truck_model.setCurrentIndex(0)
lld._analyze()
check("live load dialog calculates envelopes",
      lld.results is not None
      and "truck" in lld.results.cases
      and "envelope" in lld.results.cases)
check("live load dialog has no result tabs",
      lld.tabs.count() == 2 and not hasattr(lld, "plot"))
lld.close()
from app.lane_dialog import LaneDialog  # noqa: E402

lane_nodes = sorted(win.project.nodes)[:2]
lane_dlg = LaneDialog(win.project, lane_nodes)
lane_dlg._pick_nodes()
lane_dlg.offset.setValue(1.5)
lane_dlg._apply()
check("lane dialog creates a lane", len(lane_dlg.lanes) == 1)
lane = next(iter(lane_dlg.lanes.values()))
check("lane dialog uses selected nodes",
      abs(lane.start[0] - win.project.nodes[lane_nodes[0]].x) < 1e-6
      and abs(lane.end[0] - win.project.nodes[lane_nodes[1]].x) < 1e-6)
check("lane dialog applies lateral shift", abs(lane.offset - 1500.0) < 1e-6)
check("lane preview follows shift", abs(lane_dlg.preview.offset - 1500.0) < 1e-6)
check("lane section preview follows shift",
      abs(lane_dlg.section_preview.offset - 1500.0) < 1e-6)
win.project.lanes = {lane.tag: lane}
win.refresh_all()
_stack = [win.tree.topLevelItem(i)
          for i in range(win.tree.topLevelItemCount())]
lane_group = None
while _stack:
    _item = _stack.pop()
    if _item.text(0).startswith("Traffic Lanes"):
        lane_group = _item
        break
    _stack.extend(_item.child(i) for i in range(_item.childCount()))
check("lane tree group lists lane",
      lane_group is not None and lane_group.childCount() == 1)
lld2 = LiveLoadDialog(win.project, [])
lld2._refresh_lanes()
lld2.lane_combo.setCurrentIndex(1)
lld2._lane_changed()
check("live load dialog reads saved lane",
      abs(lld2.config().lane_offset - 1.5) < 1e-6
      and lld2.config().lane_start is not None
      and lld2.config().lane_end is not None)
lld2.close()
win.project.lanes.clear()
win.refresh_all()
lane_dlg.close()
first_beam = next((tag for tag, e in win.project.elements.items()
                   if e.kind == "beam"), None)
if first_beam is not None:
    chain_dlg = LaneDialog(win.project, [], [first_beam])
    chain_dlg._pick_elements()
    check("lane from selected element chain",
          len(chain_dlg._points) == 2 and len(chain_dlg._elements) == 1)
    a, b = chain_dlg._points[0], chain_dlg._points[-1]
    chain_dlg._reverse_chain()
    check("lane chain direction reverses",
          chain_dlg._points[0] == b and chain_dlg._points[-1] == a)
    chain_dlg.close()
from app.vehicle_dialog import VehicleDialog  # noqa: E402
from app.live_load_case_dialog import LiveLoadCaseDialog  # noqa: E402
from app.model import Lane  # noqa: E402

vehicle_dlg = VehicleDialog(win.project)
check("vehicle dialog starts with empty vehicle list", len(vehicle_dlg.vehicles) == 0)
vehicle_dlg._apply()
check("vehicle dialog adds vehicle from controls", len(vehicle_dlg.vehicles) == 1)
win.project.vehicles = dict(vehicle_dlg.vehicles)
vehicle_dlg.close()
first_beam = next((tag for tag, e in win.project.elements.items()
                   if e.kind == "beam"), None)
if first_beam is not None:
    e = win.project.elements[first_beam]
    a, b = win.project.node_xyz(e.nodes[0]), win.project.node_xyz(e.nodes[1])
    win.project.lanes[3] = Lane(3, "Test lane", a, b, 0.0,
                                points=[a, b], element_tags=[first_beam])
    case_dlg = LiveLoadCaseDialog(win.project, [])
    check("live load case selects saved vehicles and lanes",
          case_dlg.vehicle_combo.count() >= 1
          and case_dlg.lane_combo.count() == 1)
    case_dlg._analyze()
    check("live load case runs envelopes", case_dlg.results is not None)
    case_dlg.close()
    win.project.lanes.pop(3, None)
win.project.vehicles.clear()
from app.viewport import Viewport  # noqa: E402

ll_view = Viewport()
ll_view.set_project(win.project)
ll_view.set_live_load_envelope(
    [(0.0, 100.0, -50.0), (1.0, 200.0, -80.0)],
    [(0.0, (0.0, 0.0, 0.0)), (1.0, (1000.0, 0.0, 0.0))],
    "LL All", "both")
check("live-load envelope overlay state",
      ll_view.live_load_envelope is not None
      and not ll_view.show_diagrams
      and ll_view.live_load_mode == "both")
ll_view.set_live_load_envelopes(
    {"My": [(0.0, 100.0, -50.0), (1.0, 200.0, -80.0)],
     "Vz": [(0.0, 40.0, -30.0), (1.0, 60.0, -45.0)]},
    [(0.0, (0.0, 0.0, 0.0)), (1.0, (1000.0, 0.0, 0.0))],
    "LL All", "both")
check("live-load shear and moment envelopes coexist",
      set(ll_view.live_load_envelopes) == {"My", "Vz"})
ll_view.clear_live_load_envelope()
check("live-load envelope clears", ll_view.live_load_envelope is None)
ll_view.deleteLater()
check("node/element tab has selection group",
      win.a_sel_all in [b.defaultAction()
                        for b in win.ribbon._pages[2].findChildren(QToolButton)]
      and win.a_deselect in [b.defaultAction()
                             for b in win.ribbon._pages[2].findChildren(QToolButton)])
check("delete moved to Modify group",
      win.a_delete in [b.defaultAction()
                       for b in win.ribbon._pages[2].findChildren(QToolButton)])
check("structure tab has no duplicated node/element commands",
      all(a not in structure_actions for a in
          (win.a_nodes, win.a_elements, win.a_draw_element, win.a_copy,
           win.a_subdivide, win.a_mirror, win.a_delete, win.a_tables)))
check("nodes action on horizontal toolbar",
      win.a_nodes_visible in win.quick_toolbar.actions())
nodes_before = win.viewport.show_nodes
win.a_nodes_visible.trigger()
check("node visibility toggle hides nodes", win.viewport.show_nodes != nodes_before)
win.a_nodes_visible.trigger()
check("node visibility toggle restores nodes", win.viewport.show_nodes == nodes_before)
results_page = win.ribbon._pages[9]
result_actions = [b.defaultAction() for b in results_page.findChildren(QToolButton)]
check("results tab has diagrams and deformation",
      win.a_beam_diagram in result_actions and win.a_deformation in result_actions)
check("results tab has mode dropdown and animate",
      win.a_animate in result_actions and not win.mode_combo.isHidden())
check("nodes action not repeated in results",
      win.a_nodes_visible not in result_actions)
pushover_page = win.ribbon._pages[8]
pushover_actions = [b.defaultAction() for b in pushover_page.findChildren(QToolButton)]
check("pushover tab has run and hinge actions",
      win.a_pushover in pushover_actions
      and win.a_hinge_defs in pushover_actions
      and win.a_hinge_assign in pushover_actions)
check("nodes action not repeated in pushover",
      win.a_nodes_visible not in pushover_actions)
check("pushover results not repeated in pushover tab",
      win.a_pushover_results not in pushover_actions)
from app.ribbon import RibbonGroup
pushover_groups = {g.findChild(QLabel, "ribbonCaption").text()
                   for g in pushover_page.findChildren(RibbonGroup)}
check("inactive lumped plasticity group removed",
      "Lumped plasticity" not in pushover_groups, f"({sorted(pushover_groups)})")
dynamic_page = win.ribbon._pages[7]
dynamic_actions = [b.defaultAction() for b in dynamic_page.findChildren(QToolButton)]
check("dynamic tab has ground motion, time-history and spectrum actions",
      win.a_gm_catalog in dynamic_actions
      and win.a_time_history in dynamic_actions
      and win.a_spectrum in dynamic_actions)
check("modal run moved to Dynamic tab", win.a_modal in dynamic_actions)
analysis_actions = [b.defaultAction()
                    for b in win.ribbon._pages[6].findChildren(QToolButton)]
check("analysis tab has modal settings instead of run",
      win.a_modal_settings in analysis_actions
      and win.a_modal not in analysis_actions)
from app.dialogs import AnalysisDialog
ad = AnalysisDialog(win.project)
ad.show_tab("modal")
check("modal settings tab has modes and solver",
      ad.tabs.currentIndex() == 1 and ad.modes.value() >= 1
      and ad.solver.count() >= 3
      and ad.values().get("eigen_solver") in
      ("genBandArpack", "symmBandLapack", "fullGenLapack"))
ad.close()
check("properties panel action", not win.a_props_visible.isChecked())
check("properties panel hidden by default", win.props_dock.isHidden())
win.a_props_visible.trigger()
check("properties panel restores", not win.props_dock.isHidden())
win.a_props_visible.trigger()
check("properties panel collapses", win.props_dock.isHidden())
root = win.tree.topLevelItem(0)
tree_items = {root.child(i).text(0).split("   ")[0]: root.child(i)
              for i in range(root.childCount())}
check("nodes tree is a table link", tree_items["Nodes"].childCount() == 0)
check("elements tree is a table link", tree_items["Elements"].childCount() == 0)
orig_open_tables = win.open_tables
table_calls = []
win.open_tables = lambda tab=0: table_calls.append(tab)
win._tree_clicked(tree_items["Nodes"], 0)
win._tree_clicked(tree_items["Elements"], 0)
win.open_tables = orig_open_tables
check("tree links open tables", table_calls == [0, 2], f"({table_calls})")
mat_item = tree_items["Materials"].child(0)
win._tree_double(mat_item, 0)
check("tree material selects elements", len(win.viewport.sel_elements) > 0)
mat_group = tree_items["Materials"]
if mat_group.childCount() >= 2:
    first, second = mat_group.child(0), mat_group.child(1)
    first_tag = first.data(0, Qt.UserRole)[1]
    second_tag = second.data(0, Qt.UserRole)[1]
    expected = {e.tag for e in win.project.elements.values()
                if e.mat in (first_tag, second_tag)}
    win.tree.clearSelection()
    win.tree.setCurrentItem(first)
    first.setSelected(True)
    second.setSelected(True)
    win._tree_double(first, 0)
    check("ctrl multi-select tree action uses all selected items",
          bool(expected) and expected <= win.viewport.sel_elements,
          f"({len(expected)} expected, {len(win.viewport.sel_elements)} selected)")
    win.tree.clearSelection()
menu = QMenu(win)
win._build_group_menu(menu, "materials")
menu_texts = [a.text() for a in menu.actions()]
check("tree material header has add-new menu",
      any("Add new material" in text for text in menu_texts), f"({menu_texts})")
menu = QMenu(win)
win._build_group_menu(menu, "sections")
check("tree section header has add-new menu",
      any("Add new section" in a.text() for a in menu.actions()))
check("analysis icons are unique",
      len({win.a_run.icon().cacheKey(), win.a_modal.icon().cacheKey(),
           win.a_animate.icon().cacheKey()}) == 3)
check("library icons are unique",
      win.a_material.icon().cacheKey() != win.a_section.icon().cacheKey())

win.a_extruded.trigger()
check("extruded view enabled", win.viewport.show_extruded)
vp_shot = win.viewport.grab()
check("extruded view renders", not vp_shot.isNull() and vp_shot.width() > 0)
win.a_extruded.trigger()

win.clean_view()
check("clean view hides results and loads",
      not win.viewport.show_deformed and not win.viewport.show_loads
      and not win.viewport.show_node_labels
      and not win.viewport.show_element_labels)
win.a_node_labels.trigger()
check("node labels toggle alone",
      win.viewport.show_node_labels
      and not win.viewport.show_element_labels)
win.a_element_labels.trigger()
check("element labels toggle independently",
      win.viewport.show_node_labels and win.viewport.show_element_labels)
win.a_node_labels.trigger()
win.a_element_labels.trigger()
win.viewport.set_show(show_deformed=True, show_loads=True)
win.a_deformed.setChecked(True)
win.a_loads_visible.setChecked(True)

check("tree lists materials",
      tree_items["Materials"].childCount() == len(win.project.materials))
check("tree lists sections",
      tree_items["Sections"].childCount() == len(win.project.sections))
boundary_item = tree_items["Boundary"]
sup_item = next(boundary_item.child(i) for i in range(boundary_item.childCount())
                if boundary_item.child(i).text(0).startswith("Supports"))
support_groups = {}
for n in win.project.nodes.values():
    if any(n.support):
        support_groups.setdefault(n.support_code(), []).append(n.tag)
check("support tree groups identical restraint patterns",
      sup_item.childCount() == len(support_groups),
      f"({sup_item.childCount()} rows, {len(support_groups)} patterns)")
check("support tree shows comma-separated codes and counts",
      all(",".join(code) in sup_item.child(i).text(0)
          and f"({len(tags)})" in sup_item.child(i).text(0)
          for i, (code, tags) in enumerate(sorted(support_groups.items()))))
first_group = sup_item.child(0)
group_tags = set(first_group.data(0, Qt.UserRole)[1])
win.tree.clearSelection()
win.tree.setCurrentItem(first_group)
win._tree_double(first_group, 0)
check("double-click support group selects its nodes",
      win.viewport.sel_nodes == group_tags,
      f"({len(win.viewport.sel_nodes)} selected)")
check("boundary presets removed from the tree",
      all(not boundary_item.child(i).text(0).startswith("Presets")
          for i in range(boundary_item.childCount())))

print("== right-side groups tree ==")
check("groups panel action enabled", win.a_groups_visible.isChecked())
check("groups tree has structure and boundary roots",
      win.groups_tree.topLevelItemCount() == 2
      and win.groups_tree.topLevelItem(0).text(0).startswith("Structure Groups")
      and win.groups_tree.topLevelItem(1).text(0).startswith("Boundary Groups"))
structure_members = sorted(win.project.elements)[:3]
boundary_members = sorted(win.project.nodes)[:2]
win._create_group("structure", "Girders", structure_members)
win._create_group("boundary", "Piers", boundary_members)
check("structure group stores selected elements",
      win.project.structure_groups.get("Girders") == structure_members)
check("boundary group stores selected nodes",
      win.project.boundary_groups.get("Piers") == boundary_members)
structure_root = win.groups_tree.topLevelItem(0)
boundary_root = win.groups_tree.topLevelItem(1)
check("group tree lists both groups",
      structure_root.child(0).text(0).startswith("Girders")
      and boundary_root.child(0).text(0).startswith("Piers"))
win.viewport.clear_selection()
win._group_tree_double(structure_root.child(0), 0)
check("structure group double-click selects its elements",
      set(win.viewport.sel_elements) == set(structure_members))
win._group_tree_double(boundary_root.child(0), 0)
check("boundary group double-click selects its nodes",
      set(win.viewport.sel_nodes) == set(boundary_members))
clone = Project.from_dict(win.project.to_dict())
check("structure and boundary groups persist in the project",
      clone.structure_groups.get("Girders") == structure_members
      and clone.boundary_groups.get("Piers") == boundary_members)
win.project.structure_groups.pop("Girders", None)
win.project.boundary_groups.pop("Piers", None)
win._refresh_group_tree()
root = win.tree.topLevelItem(0)
tree_items = {root.child(i).text(0).split("   ")[0]: root.child(i)
              for i in range(root.childCount())}

loads_item = tree_items["Loads"]
load_cases_item = next(loads_item.child(i) for i in range(loads_item.childCount())
                       if loads_item.child(i).text(0).startswith("Load Cases"))
check("tree lists load cases",
      load_cases_item.childCount() == len(win.project.cases))
check("load tree has no per-element load rows",
      all(not loads_item.child(i).text(0).startswith(("Nodal Loads", "Element Loads"))
          for i in range(loads_item.childCount())))
case0 = load_cases_item.child(0)
win._tree_double(case0, 0)
check("double-click case selects loaded elements",
      len(win.viewport.sel_elements) > 0)
win._display_load_case("LL", True)
check("load case display", win.viewport.load_filter_active
      and "LL" in win.viewport.display_cases and win.viewport.show_loads)
win._display_load_case("LL", False)
check("load case undisplay", "LL" not in win.viewport.display_cases)
win._scenario_changed("DL")
check("scenario clears load filter", not win.viewport.load_filter_active)

print("== load label grouping ==")
from app.viewport import Viewport  # noqa: E402

label_project = default_project()
label_project.nodes = {
    1: Node(1, 0, 0, 0),
    2: Node(2, 1000, 0, 0),
    3: Node(3, 2000, 0, 0),
}
label_project.elements = {
    1: Element(1, "beam", [1, 2], 1, 1, [0, 0, 1]),
    2: Element(2, "beam", [2, 3], 1, 1, [0, 0, 1]),
}
label_view = Viewport()
label_view.resize(900, 600)
label_view.set_project(label_project, fit=True)
udl_items = [
    (None, label_project.elements[1], (0, 0, -1), -1.0, -1.0, "DL"),
    (None, label_project.elements[2], (0, 0, -1), -1.0, -1.0, "DL"),
]
labels = label_view._udl_labels(udl_items, 900, 600, 1.0, False, {})
check("continuous equal UDL is labelled once", len(labels) == 1,
      f"({len(labels)})")
udl_items[1] = (None, label_project.elements[2], (0, 0, -1), -2.0, -2.0, "DL")
labels = label_view._udl_labels(udl_items, 900, 600, 2.0, False, {})
check("changed UDL magnitude is labelled again", len(labels) == 2,
      f"({len(labels)})")
check("load labels omit units", all("kN" not in text for _pos, text, _color
                                    in labels))
label_view.deleteLater()

print("== static analysis through the GUI ==")
mainwindow.ResultsDialog = StubResults
win.run_static()
check("static results present", win.static_results is not None)
check("max displacement reasonable", 0.0 < win.static_results.max_disp < 20.0,
      f"({win.static_results.max_disp:.4f} mm)")
check("viewport shows deformed shape",
      bool(win.viewport._deformed_points()))
check("analysis hides load diagrams by default",
      not win.viewport.show_loads and not win.a_loads_visible.isChecked())
check("analysis switches to results tab", win.ribbon.current_title() == "Results")
win.a_beam_diagram.trigger()
check("beam diagrams open", win.viewport.show_diagrams
      and not win.results_dock.isHidden())
check("load case results cached", win.results_scenario in win.static_cache)
win.bridge_show_diagram({"scenario": win.results_scenario, "components": ["My"]})
check("bridge show diagram command",
      win.viewport.show_diagrams and win.viewport.diagram_components == {"My"})
win.a_beam_diagram.trigger()
check("beam diagrams clear", not win.viewport.show_diagrams)
win.viewport.show_deformed = True
win.a_deformed.setChecked(True)
display_nodes = win.viewport._display_node_map()
moved_nodes = any(
    max(abs(display_nodes[tag][i] - win.project.nodes[tag].xyz[i])
        for i in range(3)) > 1e-9
    for tag in display_nodes)
check("deformed shape moves the nodes with the elements", moved_nodes)
win.results_panel.deform_values.setChecked(True)
check("deformation values checkbox drives the viewport",
      win.viewport.show_deformation_values)
win.results_panel.deform_values.setChecked(False)
check("small deformation results use scientific notation",
      "e" in results_mod._num(0.0001).lower()
      and results_mod._num(0.0) == "0")
check("model auto-locked after analysis",
      win.model_locked and win.a_lock.isChecked() and not win.a_nodes.isEnabled())
win.a_lock.trigger()
check("lock toggle unlocks", not win.model_locked and win.a_nodes.isEnabled())

print("== load combination scenario ==")
win.scenario_combo.setCurrentText("1.4DL+1.6LL")
win.run_static()
combined = win.static_results.max_disp
check("combination amplifies DL", combined > 1.3 * 1.378, f"({combined:.3f} mm)")

print("== modal analysis (clean model) ==")
win.run_modal()
check("modal results present", win.modal_results is not None and len(win.modal_results.modes) > 0)
check("first period positive", win.modal_results.modes[0].period > 0,
      f"(T1={win.modal_results.modes[0].period:.4f} s)")
check("mode dropdown populated",
      win.mode_combo.isEnabled() and win.mode_combo.count() == len(win.modal_results.modes),
      f"({win.mode_combo.count()} modes)")
if win.mode_combo.count() > 1:
    win.mode_combo.setCurrentIndex(1)
    check("mode dropdown selects shape", win.viewport.mode_index == 2
          and win.viewport.show_deformed)
win.a_animate.trigger()
check("mode animation starts", win.viewport.is_animating())
win.a_animate.trigger()
check("mode animation stops", not win.viewport.is_animating())
check("modal analysis locks model", win.model_locked and not win.a_nodes.isEnabled())
win.a_lock.trigger()
check("model unlocked for editing", not win.model_locked and win.a_nodes.isEnabled())

print("== copy / move ==")
base_nodes = [t for t, n in win.project.nodes.items() if abs(n.x) < 1e-6]
win.viewport.select_nodes(base_nodes)
n0, e0 = len(win.project.nodes), len(win.project.elements)
old_copy = dialogs.CopyMoveDialog
dialogs.CopyMoveDialog = FakeCopy
win.copy_move()
dialogs.CopyMoveDialog = old_copy
check("copy added nodes", len(win.project.nodes) == n0 + 8,
      f"({len(win.project.nodes) - n0} added)")
check("copy added attached elements", len(win.project.elements) == e0 + 9,
      f"({len(win.project.elements) - e0} added)")

print("== mirror ==")
win.viewport.select_nodes(base_nodes)
n1 = len(win.project.nodes)
old_mirror = dialogs.MirrorDialog
dialogs.MirrorDialog = FakeMirror
win.mirror()
dialogs.MirrorDialog = old_mirror
check("mirror added nodes", len(win.project.nodes) == n1 + 8,
      f"({len(win.project.nodes) - n1} added)")
mirrored = [win.project.nodes[t] for t in win.viewport.sel_nodes]
check("mirror uses plane coordinate",
      bool(mirrored) and all(abs(n.x - 6000.0) < 1e-6 for n in mirrored),
      f"(x={mirrored[0].x if mirrored else 'none'})")
md = dialogs.MirrorDialog(win)
md.plane.setCurrentIndex(2)
md.coordinate.setValue(6.0)
axis, offset, _, _ = md.spec()
check("mirror dialog coordinate converted", axis == 0 and abs(offset - 6000.0) < 1e-6)
win.viewport.set_mirror_plane(0, 6000.0)
check("mirror plane preview set", win.viewport.mirror_plane == (0, 6000.0))
win.viewport.clear_mirror_plane()
check("mirror plane preview cleared", win.viewport.mirror_plane is None)

print("== undo / redo ==")
win.undo()
check("undo removed mirror nodes", len(win.project.nodes) == n1)
win.undo()
check("undo removed copied nodes", len(win.project.nodes) == n0)
win.redo()
check("redo restored copied nodes", len(win.project.nodes) == n1)
win.redo()
check("redo restored mirror", len(win.project.nodes) == n1 + 8)

print("== supports and loads ==")
win.viewport.select_nodes([1])
old_support = dialogs.SupportDialog
dialogs.SupportDialog = FakeSupport
win.assign_supports()
dialogs.SupportDialog = old_support
check("support assigned", win.project.nodes[1].support == [True] * 6)

old_nl = dialogs.NodalLoadDialog
dialogs.NodalLoadDialog = FakeNodalLoad
win.viewport.select_nodes([2])
win.nodal_loads()
dialogs.NodalLoadDialog = old_nl
check("nodal load added", any(l.node == 2 and l.case == "WIND"
                              and abs(l.values[0] - 50) < 1e-9
                              for l in win.project.nodal_loads))

old_el = dialogs.ElementLoadDialog
dialogs.ElementLoadDialog = FakeElementLoad
win.viewport.select_elements([1])
win.element_loads()
dialogs.ElementLoadDialog = old_el
check("element load added", any(l.elem == 1 and l.case == "LL"
                                for l in win.project.elem_loads))

print("== tables dialog round trip ==")
dlg_case = TablesDialog(win.project, case_filter="LL")
visible = [r for r in range(dlg_case.page_eleload.table.rowCount())
           if not dlg_case.page_eleload.table.isRowHidden(r)]
check("load table filters by case",
      bool(visible) and all(dlg_case.page_eleload.table.item(r, 2).text() == "LL"
                            for r in visible))
check("load table keeps other cases",
      len(dlg_case._collect().elem_loads) == len(win.project.elem_loads))

dlg = TablesDialog(win.project)
support_page = dlg.page_supports
restrained_count = sum(1 for n in win.project.nodes.values() if any(n.support))
check("supports table separates restrained nodes",
      support_page.restrained_group.childCount() == restrained_count
      and support_page.unrestrained_group.childCount()
      == len(win.project.nodes) - restrained_count)
check("unrestrained support group starts collapsed",
      not support_page.unrestrained_group.isExpanded())
check("supports table keeps all rows editable",
      len(support_page.rows()) == len(win.project.nodes))
check("support values use a 0/1 editor",
      all(isinstance(support_page.tree.itemDelegateForColumn(column),
                     SupportValueDelegate)
          for column in range(1, 7)))
support_child = support_page.restrained_group.child(0)
support_child.setText(1, "2")
try:
    dlg._collect()
    check("supports table rejects non 0/1 values", False)
except ValueError:
    check("supports table rejects non 0/1 values", True)
support_child.setText(1, "1")
dlg.page_nodes.table.setRangeSelected(QTableWidgetSelectionRange(0, 0, 0, 3), True)
dlg.page_nodes.table.copy_selection()
check("table copies tab-separated text", "\t" in QApplication.clipboard().text())
QApplication.clipboard().setText("1\t1.5\t2.5\t3.5\n2\t4.0\t5.0\t6.0")
dlg.page_nodes.table.setCurrentCell(0, 0)
dlg.page_nodes.table.paste_clipboard()
p_paste = dlg._collect()
check("table pastes Excel block",
      abs(p_paste.nodes[1].x - UNITS.length_base(1.5)) < 1e-9
      and abs(p_paste.nodes[2].z - UNITS.length_base(6.0)) < 1e-9)
dlg.page_nodes.table.item(0, 1).setText("250")
p2 = dlg._collect()
check("table edit applied", abs(p2.nodes[1].x - UNITS.length_base(250.0)) < 1e-9)
dlg.page_nodes.table.item(0, 1).setText("not-a-number")
try:
    dlg._collect()
    check("table validation rejects text", False)
except ValueError:
    check("table validation rejects text", True)

print("== element loads, help and run control ==")
from app.dialogs import ElementLoadDialog
eld = ElementLoadDialog(win.project, [])
check("element load default is zero", eld.value.value() == 0.0)
check("element load shows two decimals",
      eld.value.decimals() == 2 and eld.value2.decimals() == 2
      and eld.position.decimals() == 2)
eld.close()

from app.faq import FaqDialog
faq = FaqDialog(win)
check("FAQ includes official OpenSees links",
      "opensees.berkeley.edu" in faq.browser.toHtml()
      and "openseespydoc.readthedocs.io" in faq.browser.toHtml())
faq.close()

from app.runcontrol import RunControlDialog
rc = RunControlDialog(win.project, win.scenario_combo.currentText())
avail = rc.availability()
check("run control enables static and modal", avail["static"] and avail["modal"])
check("run control disables pushover without hinges", not avail["pushover"])
check("run control checks static only by default",
      rc.selected() == ["static"], f"({rc.selected()})")
win.project.settings["modal_configured"] = True
rc2 = RunControlDialog(win.project, win.scenario_combo.currentText())
check("run control checks configured modal",
      "modal" in rc2.selected(), f"({rc2.selected()})")
rc2.close()
win.project.settings.pop("modal_configured", None)
rc.close()

print("== tree drag and drop ==")
from app.dnd import MODEL_ITEM_MIME
root_now = win.tree.topLevelItem(0)
materials_group = next(root_now.child(i) for i in range(root_now.childCount())
                       if root_now.child(i).text(0).startswith("Materials"))
material_item = materials_group.child(0)
check("tree exports a drag payload",
      win.tree.mimeData([material_item]).hasFormat(MODEL_ITEM_MIME))
target_elements = sorted(win.project.elements)[:2]
material_tag = next(iter(win.project.materials))
win.viewport.select_elements(target_elements)
win._apply_tree_drop("material", material_tag)
check("dragging a material assigns selected elements",
      all(win.project.elements[t].mat == material_tag for t in target_elements))
win.undo()
section_tag = next(iter(win.project.sections))
win.viewport.select_elements(target_elements)
win._apply_tree_drop("section", section_tag)
check("dragging a section assigns selected elements",
      all(win.project.elements[t].sec == section_tag for t in target_elements))
win.undo()
target_node = next(iter(win.project.nodes))
win.viewport.select_nodes([target_node])
win._apply_tree_drop("support_preset", "fixed")
check("dragging a support preset fixes selected nodes",
      all(win.project.nodes[target_node].support))
win.undo()

print("== springs and rigid constraints ==")
from app.boundary_dialogs import SpringDialog
sd = SpringDialog(win.project, [target_node])
check("spring dialog default", sd.dof.currentData() == 1
      and sd.kind.currentData() == "linear")
sd.dof.setCurrentIndex(sd.dof.findData(3))
sd.kind.setCurrentIndex(sd.kind.findData("multilinear"))
sd.behavior.setCurrentIndex(sd.behavior.findData("tension"))
spec = sd.spec()
check("spring dialog spec", spec["dof"] == 3 and spec["kind"] == "multilinear"
      and spec["k"] > 0 and len(spec["curve"]) == 3)
check("spring tension-only behavior", spec["behavior"] == "tension")
check("spring curve converts display units",
      spec["curve"][1] == [1000.0, 10.0],
      f"({spec['curve'][1]})")
sd.close()

from app.model import BoundaryConstraint, SpringSupport
spring_tag = win.project.next_spring()
win.project.springs[spring_tag] = SpringSupport(
    spring_tag, target_node, dof=3, kind="linear", k=10.0)
constraint_tag = win.project.next_constraint()
other_node = next(t for t in win.project.nodes if t != target_node)
win.project.constraints[constraint_tag] = BoundaryConstraint(
    constraint_tag, "equal_dof", target_node, [other_node], [1, 2, 3])
win.refresh_all()
root_now = win.tree.topLevelItem(0)
boundary = next(root_now.child(i) for i in range(root_now.childCount())
                if root_now.child(i).text(0).startswith("Boundary"))
boundary_names = [boundary.child(i).text(0).split("   ")[0]
                  for i in range(boundary.childCount())]
check("tree lists point springs and constraints",
      "Point Springs" in boundary_names and "Constraints" in boundary_names)
check("project stores spring and constraint",
      spring_tag in win.project.springs
      and constraint_tag in win.project.constraints)
win.project.springs.pop(spring_tag, None)
win.project.constraints.pop(constraint_tag, None)
win.refresh_all()

print("== save / load ==")
tmp = os.path.join(tempfile.gettempdir(), "oss_roundtrip.ospj")
win.project.save(tmp)
loaded = Project.load(tmp)
check("save/load node count", len(loaded.nodes) == len(win.project.nodes))
check("save/load element count", len(loaded.elements) == len(win.project.elements))
check("save/load combos", list(loaded.combos) == list(win.project.combos))
check("save/load self weight", loaded.self_weight == win.project.self_weight)

dp = default_project()
dp.nodes = {1: Node(1, 0, 0, 0), 2: Node(2, 0, 0, 1000)}
dp.elements = {
    1: Element(1, "bearing", [1, 2], 1, 1,
               device={"type": "bearing", "kv": 1000.0}),
    2: Element(2, "force_beam", [2, 1], 1, 1,
               integration="Legendre", integration_points=7),
}
dp2 = Project.from_dict(dp.to_dict())
check("device properties round trip",
      dp2.elements[1].device.get("kv") == 1000.0)
check("frame integration round trip",
      dp2.elements[2].integration == "Legendre"
      and dp2.elements[2].integration_points == 7)

print("== unit selector ==")
check("default force unit", win.units_force.currentText() == "kN",
      f"({win.units_force.currentText()})")
check("default length unit", win.units_length.currentText() == "m",
      f"({win.units_length.currentText()})")

n0 = win.project.nodes[9]
x0 = n0.x
win.units_force.setCurrentText("N")
win.units_length.setCurrentText("m")
check("unit globals applied", UNITS.force_unit == "N" and UNITS.length_unit == "m")
check("model stays in base units", abs(win.project.nodes[9].x - x0) < 1e-9,
      f"({win.project.nodes[9].x})")
win.viewport.select_nodes([9])
check("node props converted", abs(win.nd_x.value() - x0 / 1000.0) < 1e-6,
      f"({win.nd_x.value():.3f} m)")
win._edit_node(9)
check("context edit opens node properties",
      win.viewport.sel_nodes == {9} and win.props.currentIndex() == 1
      and not win.props_dock.isHidden())
win._edit_element(1)
check("context edit opens element properties",
      win.viewport.sel_elements == {1} and win.props.currentIndex() == 2)
check("viewport exposes a context-menu signal",
      hasattr(win.viewport, "contextMenuRequested"))
win.viewport.select_nodes([9])
win._on_selection()

dlg_u = TablesDialog(win.project)
row5 = next(r for r in range(dlg_u.page_nodes.table.rowCount())
            if dlg_u.page_nodes.table.item(r, 0).text() == "9")
shown_x = float(dlg_u.page_nodes.table.item(row5, 1).text())
check("tables converted", abs(shown_x - x0 / 1000.0) < 1e-6, f"({shown_x} m)")
collected = dlg_u._collect()
check("tables convert back", abs(collected.nodes[9].x - x0) < 1e-3,
      f"({collected.nodes[9].x:.3f} mm)")

nl = win.project.nodal_loads[0]
rowl = next(r for r in range(dlg_u.page_nodal.table.rowCount())
            if dlg_u.page_nodal.table.item(r, 0).text() == str(nl.tag))
shown_f = float(dlg_u.page_nodal.table.item(rowl, 3).text())
check("load table converted", abs(shown_f - UNITS.force(nl.values[0])) < 1e-6,
      f"({shown_f} N)")
got_nl = next(l for l in collected.nodal_loads if l.tag == nl.tag)
check("load table converts back", abs(got_nl.values[0] - nl.values[0]) < 1e-3)

sec = next(iter(win.project.sections.values()))
rows = next(r for r in range(dlg_u.page_sections.table.rowCount())
            if dlg_u.page_sections.table.item(r, 0).text() == str(sec.tag))
shown_b = float(dlg_u.page_sections.table.item(rows, 3).text())
check("section table converted", abs(shown_b - sec.b / 1000.0) < 1e-6,
      f"({shown_b} m)")
got_sec = next(s for s in collected.sections.values() if s.tag == sec.tag)
check("section table converts back", abs(got_sec.b - sec.b) < 1e-3)

win.nd_x.setValue(win.nd_x.value() + 1.0)
win._apply_node_props()
check("node props write converted", abs(win.project.nodes[9].x - (x0 + 1000.0)) < 1e-3,
      f"({win.project.nodes[9].x:.3f} mm)")
win.undo()
check("node props edit undone", abs(win.project.nodes[9].x - x0) < 1e-9)

nd = dialogs.NodeDialog(win.project)
nd.x.setValue(2.0)
check("node dialog converts", abs(nd.positions()[0][0] - 2000.0) < 1e-9)

ed = dialogs.ElementDialog(win.project, [])
ed.thickness.setValue(0.05)
check("element dialog converts", abs(ed.spec()["thickness"] - 50.0) < 1e-9)
ed.kind.setCurrentIndex(ed.kind.findData("truss_tension"))
check("element dialog tension-only truss",
      ed.spec()["kind"] == "truss" and ed.spec()["behavior"] == "tension")
ed.kind.setCurrentIndex(ed.kind.findData("cable"))
cable_spec = ed.spec()
check("element dialog cable type", cable_spec["kind"] == "cable")
ed.kind.setCurrentIndex(ed.kind.findData("force_beam"))
frame_spec = ed.spec()
check("element dialog forceBeamColumn",
      frame_spec["kind"] == "force_beam"
      and frame_spec["integration"] == "Lobatto"
      and frame_spec["integration_points"] == 5)
ed.integration.setCurrentIndex(ed.integration.findData("Legendre"))
ed.int_points.setValue(7)
check("element dialog beam integration",
      ed.spec()["integration"] == "Legendre"
      and ed.spec()["integration_points"] == 7)
ed.close()

md = dialogs.MaterialDialog(win.project)
mtag = next(iter(md.materials))
md.E.setValue(2.1e11)
check("material dialog converts", abs(md.materials[mtag].E - 210.0) < 1e-6,
      f"({md.materials[mtag].E:.3f} kN/mm²)")

check("material dialog shows two decimals",
      md.E.decimals() == 2 and md.nu.decimals() == 2
      and md.rho.decimals() == 2)

sd = dialogs.SectionDialog(win.project)
check("section manager lists current model sections",
      sd.table.rowCount() == len(sd.sections) and sd.current is not None)
sed = sd.create_add_editor()
sed.show()
app.processEvents()
check("section editor has Standard, Custom, Value tabs",
      sed.tabs.count() == 3
      and "Standard" in sed.tabs.tabText(0)
      and "Custom" in sed.tabs.tabText(1)
      and "Value" in sed.tabs.tabText(2))
check("section dialog shows two decimals",
      sed.b.decimals() == 2 and sed.h.decimals() == 2
      and sed.d.decimals() == 2)
sed.tabs.setCurrentIndex(1)
app.processEvents()
sed.b.setValue(0.5)
check("section dialog converts", abs(sed.current.b - 500.0) < 1e-6,
      f"({sed.current.b:.3f} mm)")
check("AISC database loaded", len(steelsections.AISC["W"][1]) > 250)
check("CISC database loaded", len(steelsections.CISC["W"][1]) > 250)
sed.tabs.setCurrentIndex(0)
sed.db.setCurrentIndex(sed.db.findData("AISC"))
sed.family.setCurrentIndex(sed.family.findData("W"))
sed.std_section.setCurrentIndex(sed.std_section.findText("W12X26"))
app.processEvents()
check("AISC W section selected from dropdown",
      sed.current.is_standard and sed.current.designation == "W12X26"
      and abs(sed.current.A - 4940.0) < 1e-6
      and abs(sed.current.Iy - 84.9e6) < 1e3
      and sed._std_dim_rows["tf"][1].isVisible()
      and not sed._std_dim_rows["t"][1].isVisible(),
      f"({sed.current.A:.0f} mm²)")
sed.db.setCurrentIndex(sed.db.findData("CISC"))
sed.family.setCurrentIndex(sed.family.findData("W"))
sed.std_section.setCurrentIndex(sed.std_section.findText("W310x39"))
app.processEvents()
check("CISC W section selected from dropdown",
      sed.current.designation == "W310x39"
      and abs(sed.current.A - 4940.0) < 1e-6)
sed.family.setCurrentIndex(sed.family.findData("HSS Rect"))
app.processEvents()
check("HSS Rect dropdown populates & shows H, B, t only",
      sed.std_section.count() > 50 and sed.current.shape == "Box"
      and sed._std_dim_rows["t"][1].isVisible()
      and not sed._std_dim_rows["tf"][1].isVisible())
sed.tabs.setCurrentIndex(1)
sed.shape.setCurrentIndex(sed.shape.findData("Hexagon"))
app.processEvents()
check("custom hexagonal shape hides unrelated dimensions",
      sed.current.shape == "Hexagon"
      and sed.current.catalog == "Custom" and sed.current.A > 0
      and sed.d.isVisible() and not sed.b.isVisible() and not sed.tw.isVisible())
section_count = len(sd.sections)
sed._apply_and_continue()
check("Apply button adds editor section to manager list",
      len(sd.sections) == section_count + 1
      and list(sd.sections.values())[-1].shape == "Hexagon"
      and sd.table.rowCount() == section_count + 1)
sed.close()
sd.close()

dp = default_project()
check("default sections",
      [s.name for s in dp.sections.values()]
      == ["W610x82", "W610x92", "Rect 300x600"])
check("no default plate section",
      all(s.name != "Plate 100 mm" for s in dp.sections.values()))

dev = DeviceDialog(win.project, [1, 2], "bearing")
bearing_spec = dev.spec()
check("bearing dialog spec", bearing_spec["kind"] == "bearing"
      and bearing_spec["device"]["kv"] > 0
      and bearing_spec["device"]["k_init"] > 0)
dev.kind.setCurrentIndex(dev.kind.findData("isolator"))
isolator_spec = dev.spec()
check("isolator dialog spec", isolator_spec["kind"] == "isolator"
      and isolator_spec["device"]["d2"] > isolator_spec["device"]["d1"])
dev.kind.setCurrentIndex(dev.kind.findData("damper_oil"))
damper_spec = dev.spec()
check("oil damper dialog spec", damper_spec["kind"] == "damper"
      and "fr" in damper_spec["device"]
      and damper_spec["device"]["direction"] == 1)
dev.close()

p_std = win.project.clone()
s_std = Section(999, "W12X26", "I-Shape", b=165.0, h=310.0, d=310.0,
                t=0.0, tw=5.84, tf=9.65)
s_std.A, s_std.Iy, s_std.Iz, s_std.J = 4940.0, 84.9e6, 7.2e6, 125000.0
s_std.catalog, s_std.designation, s_std.family = "AISC", "W12X26", "W"
p_std.sections[999] = s_std
td_std = TablesDialog(p_std)
p_std2 = td_std._collect()
check("standard section properties survive tables",
      abs(p_std2.sections[999].A - 4940.0) < 1e-6
      and abs(p_std2.sections[999].Iy - 84.9e6) < 1.0)

UNITS.set("kip", "ft")
dlg_ft = TablesDialog(win.project)
p_ft = dlg_ft._collect()
ft_err = max(abs(p_ft.nodes[t].x - win.project.nodes[t].x)
             for t in win.project.nodes)
check("ft table round trip", ft_err < 0.01, f"(max {ft_err:.5f} mm)")
sec_ft = next(s for s in p_ft.sections.values() if s.tag == sec.tag)
check("ft section round trip", abs(sec_ft.b - sec.b) < 0.01,
      f"({sec_ft.b:.4f} mm)")

UNITS.set("kip", "ft")
check("kip conversion", abs(UNITS.force(1.0) - 0.2248089431) < 1e-9,
      f"({UNITS.force(1.0):.6f} kip)")
check("ft conversion", abs(UNITS.length(304.8) - 1.0) < 1e-12)
m0 = 1000.0
check("moment round trip", abs(UNITS.moment_base(UNITS.moment(m0)) - m0) < 1e-9)

win.units_force.setCurrentText("kN")
win.units_length.setCurrentText("m")
check("units restored", UNITS.force_unit == "kN" and UNITS.length_unit == "m")

print("== delete a load case ==")
if win.model_locked:
    win.a_lock.trigger()
old_box = mainwindow.QMessageBox


class YesBox:
    Yes = old_box.Yes

    @staticmethod
    def question(*_args, **_kwargs):
        return old_box.Yes


mainwindow.QMessageBox = YesBox
try:
    win._delete_load_case("WIND")
finally:
    mainwindow.QMessageBox = old_box
check("load case deleted", "WIND" not in win.project.cases)
check("deleted case loads removed",
      all(load.case != "WIND" for load in win.project.nodal_loads + win.project.elem_loads))
check("deleted case removed from combinations",
      all(all(case != "WIND" for case, _f in combo.factors)
          for combo in win.project.combos.values()))

print("== element subdivision ==")
target = next(t for t, e in win.project.elements.items()
              if e.kind == "beam" and len(e.nodes) == 2)
n_before, e_before = len(win.project.nodes), len(win.project.elements)
win.viewport.select_elements([target])
old_subdivide = dialogs.SubdivideDialog
dialogs.SubdivideDialog = FakeSubdivide
win.subdivide()
dialogs.SubdivideDialog = old_subdivide
check("subdivide replaced original", target not in win.project.elements)
check("subdivide created four segments",
      len(win.project.elements) == e_before - 1 + 4,
      f"({len(win.project.elements) - e_before:+d} elements)")
check("subdivide added intermediate nodes",
      len(win.project.nodes) == n_before + 3,
      f"({len(win.project.nodes) - n_before:+d} nodes)")
check("subdivide selects new segments", len(win.viewport.sel_elements) == 4)

print("== pushover module ==")
win.load_example()
old_pushover = dialogs.PushoverDialog
dialogs.PushoverDialog = FakePushover
old_show_pushover = win.show_pushover_results
win.show_pushover_results = lambda: None
try:
    win.pushover()
finally:
    dialogs.PushoverDialog = old_pushover
    win.show_pushover_results = old_show_pushover
check("pushover results created",
      win.pushover_results is not None and len(win.pushover_results.steps) == 5,
      f"({len(win.pushover_results.steps) if win.pushover_results else 0} steps)")
if win.pushover_results:
    check("pushover capacity curve increases",
          win.pushover_results.steps[-1].base_shear
          > win.pushover_results.steps[0].base_shear)
    check("pushover results expose a step state",
          bool(win.pushover_results.static_at(-1).displacements))
check("pushover results action enabled", win.a_pushover_results.isEnabled())
check("pushover locks model", win.model_locked)
if win.pushover_results:
    from app.pushover import PushoverResultsDialog
    pd = PushoverResultsDialog(win.project, win.pushover_results)
    check("pushover results dialog lists steps",
          pd.step_combo.count() == len(win.pushover_results.steps)
          and pd.plot.results is not None)
    from app.hinges import AssignHingesDialog, HingeLibraryDialog
    from app.hysteresis import HysteresisDialog
    from app.hinge_catalog import defaults as hinge_defaults
    hl = HingeLibraryDialog(win.project)
    check("hinge library has one tab per family", hl.tabs.count() == 6)
    empty_lib = HingeLibraryDialog(Project())
    check("empty hinge library is empty",
          all(widget.count() == 0 for widget in empty_lib.lists.values()))
    empty_lib._new()
    check("new hinge uses current family",
          empty_lib.current is not None
          and empty_lib.current.material == "Steel01")
    empty_lib.close()
    hl.tabs.setCurrentIndex(2)  # Hysteretic family
    check("hinge library groups definitions by family",
          hl.lists["Hysteretic"].count() == 1
          and hl.lists["Steel"].count() == 0)
    hl.lists["Hysteretic"].setCurrentRow(0)
    check("hysteretic hinge exposes hysteretic parameters",
          "pinchX" in hl._param_widgets and "beta" in hl._param_widgets)
    hl.tabs.setCurrentIndex(0)  # Steel family
    empty_steel = HingeLibraryDialog(Project())
    empty_steel._new()
    check("steel hinge exposes steel parameters",
          "fy" in empty_steel._param_widgets
          and "b" in empty_steel._param_widgets
          and "pinchX" not in empty_steel._param_widgets)
    empty_steel.close()
    hl.close()
    ah = AssignHingesDialog(win.project)
    beam_count = sum(1 for e in win.project.elements.values() if e.kind == "beam")
    check("assign hinges lists all beam elements",
          ah.table.rowCount() == beam_count, f"({ah.table.rowCount()})")
    check("assign hinges shows current assignment",
          all(ah.table.cellWidget(r, 3).currentData() == 1
              for r in range(ah.table.rowCount())))
    ah.accept()
    check("assign hinges collects assignments",
          len(ah.assignments) == beam_count)
    for model in ("Steel01", "Concrete02", "Hysteretic", "HystereticSM",
                  "Pinching4", "FlagShape"):
        hd = HysteresisDialog(model, hinge_defaults(model))
        check(f"{model} parameter definitions", hd.table.rowCount() >= 3)
        hd.close()
    setup = dialogs.PushoverDialog(win.project)
    check("pushover dialog reports hinge definitions",
          "hinge definition" in setup.hinge_summary.text())
    check("pushover dialog exposes hysteresis diagram",
          setup.preview_btn.text().startswith("Hysteresis"))
    setup.close()

    # An unassigned definition plus unused material/section/case for color checks.
    win.project.hinge_defs[2] = HingeDefinition(
        2, "Unused Hinge", "Steel01", "Steel", 0.1,
        {"fy": 0.235, "b": 0.02})
    from app.model import LoadCase
    win.project.cases["EMPTY"] = LoadCase("EMPTY", "Dead")
    win._refresh_tree()
    root = win.tree.topLevelItem(0)
    items = {root.child(i).text(0).split("   ")[0]: root.child(i)
             for i in range(root.childCount())}
    hinge_group = items.get("Hinges")
    check("tree lists hinge types",
          hinge_group is not None and hinge_group.childCount() == 2
          and "Hysteretic" in hinge_group.child(0).text(0))
    blue = "#0f6fb8"
    check("unused material is blue",
          items["Materials"].child(1).foreground(0).color().name() == blue)
    check("used material is not blue",
          items["Materials"].child(0).foreground(0).color().name() != blue)
    check("unused section is blue",
          items["Sections"].child(0).foreground(0).color().name() == blue)
    check("used section is not blue",
          items["Sections"].child(1).foreground(0).color().name() != blue)
    loads_group = items.get("Loads")
    load_cases = next((loads_group.child(i) for i in range(loads_group.childCount())
                       if loads_group.child(i).text(0).startswith("Load Cases")),
                      None)
    case_names = [load_cases.child(i).text(0).split("   ")[0]
                  for i in range(load_cases.childCount())]
    empty_row = case_names.index("EMPTY")
    check("unused load case is blue",
          load_cases.child(empty_row).foreground(0).color().name() == blue)
    check("used load case is not blue",
          load_cases.child(0).foreground(0).color().name() != blue)
    check("unassigned hinge is blue",
          hinge_group.child(1).foreground(0).color().name() == blue)
    check("assigned hinge is not blue",
          hinge_group.child(0).foreground(0).color().name() != blue)
    if hinge_group is not None and hinge_group.childCount() > 0:
        calls = []
        old_edit_defs = win.edit_hinge_defs
        win.edit_hinge_defs = lambda: calls.append(True)
        win._tree_double(hinge_group.child(0), 0)
        win.edit_hinge_defs = old_edit_defs
        check("double-click hinge opens library", bool(calls))

print("== time-history module ==")
from app.dialogs import TimeHistoryDialog
from app.timehistory import TimeHistoryResultsDialog
from app.opsgen import TimeHistoryResults
from app.model import TimeHistoryCase

check("time-history actions present",
      all(hasattr(win, name) for name in
          ("a_ground_motion", "a_time_history", "a_time_history_results")))
check("time-history results initially disabled",
      not win.a_time_history_results.isEnabled())
thp = Project()
thp.time_history = TimeHistoryCase(source="sine", dt=0.01, n_steps=20,
                                   sine_amplitude=0.10, sine_period=1.0)
thd = TimeHistoryDialog(thp)
thd.steps.setValue(20)
spec = thd.spec()
check("time-history dialog spec",
      spec.source == "sine" and spec.n_steps == 20)
thd.close()
rows = 20
fake = TimeHistoryResults(
    case_name="TH test", ground_motion="sine", direction=1, dt=0.01,
    n_steps=rows, n_steps_requested=rows,
    time=[i * 0.01 for i in range(rows)],
    node_disp={1: [[0.0] * 6 for _ in range(rows)],
               2: [[0.01 * i, 0.0, 0.0, 0.0, 0.0, 0.0]
                   for i in range(rows)]},
    node_vel={1: [[0.0] * 6 for _ in range(rows)],
              2: [[0.0] * 6 for _ in range(rows)]},
    node_accel={1: [[0.0] * 6 for _ in range(rows)],
                2: [[0.0] * 6 for _ in range(rows)]},
    element_forces={1: [[0.0, 0.0, 1.0, 0.0, 2.0, 0.0,
                         0.0, 0.0, -1.0, 0.0, 3.0, 0.0]
                        for _ in range(rows)]},
    peak_disp=0.19, peak_vel=0.0, peak_accel=0.0)
td = TimeHistoryResultsDialog(thp, fake)
check("time-history results dialog selects peak node",
      td.node.currentData() == 2 and td.plot.results is not None)
check("time-history force table present", td.forces.rowCount() == 1)
seen = []
td.stepSelected.connect(seen.append)
td.slider.setValue(3)
check("time-history step slider emits",
      td.current_step == 3 and seen == [3])
td.close()
win.time_history_results = fake
win.a_time_history_results.setEnabled(True)
win._clear_results()
check("time-history results clear",
      win.time_history_results is None
      and not win.a_time_history_results.isEnabled())

print("== ground-motion catalog and response spectrum ==")
from app.groundmotion_dialog import (GroundMotionCatalogDialog,
                                     GroundMotionRecordDialog)
from app.response_spectrum import (ResponseSpectrumDialog,
                                   ResponseSpectrumResultsDialog)
from app.model import GroundMotionRecord, ResponseSpectrumCase
from app.opsgen import ResponseSpectrumResults

gm_dir = tempfile.mkdtemp(prefix="osstudio_gm_gui_")
gm_path = os.path.join(gm_dir, "demo.txt")
with open(gm_path, "w", encoding="utf-8") as fh:
    for i in range(60):
        fh.write(f"{i * 0.01:.2f} {0.1 * math.sin(i / 5.0):.6f}\n")
catalog = Project()
catalog.ground_motions[1] = GroundMotionRecord(
    1, "Demo record", gm_path, "two_column", 0.01, 60, 1.0, "test")
cd = GroundMotionCatalogDialog(catalog)
check("ground-motion catalog lists records", cd.table.rowCount() == 1)
check("ground-motion catalog preview", len(cd.preview.values) == 60)
cd.close()
rd = GroundMotionRecordDialog(catalog, catalog.ground_motions[1])
check("ground-motion record dialog", rd.name.text() == "Demo record"
      and rd.format.currentData() == "two_column")
rd.close()
rs_project = Project()
rs_project.ground_motions = dict(catalog.ground_motions)
sd = ResponseSpectrumDialog(rs_project)
check("response-spectrum dialog rows", sd.table.rowCount() >= 2)
sd.accept()
rs_spec = sd.spec()
check("response-spectrum case spec",
      len(rs_spec.periods) >= 2 and rs_spec.combination in ("SRSS", "CQC"))
check("response-spectrum actions",
      hasattr(win, "a_spectrum_case") and hasattr(win, "a_spectrum")
      and hasattr(win, "a_spectrum_results")
      and not win.a_spectrum_results.isEnabled())
rs_fake = ResponseSpectrumResults(
    case_name="RS test", direction=1, damping_ratio=0.05,
    combination="SRSS", n_modes=2,
    periods=[0.0, 0.5, 1.0], accelerations=[0.4, 0.8, 0.4],
    modal_periods=[0.2, 0.5], modal_mass_ratios=[80.0, 15.0],
    modal_cumulative_ratios=[80.0, 95.0],
    node_disp={1: [0.0] * 6, 2: [0.1, 0.0, 0.0, 0.0, 0.0, 0.0]},
    element_forces={1: [0.0] * 12}, element_kind={1: "beam"},
    peak_disp=0.1)
rsd = ResponseSpectrumResultsDialog(rs_project, rs_fake)
check("response-spectrum results dialog",
      rsd.table.rowCount() == 2 and rsd.plot.results is not None)
rsd.close()

print("== view visibility and draw element ==")
nodes = sorted(win.project.nodes)
win.viewport.select_nodes(nodes[:1])
win.activate_selection()
check("activate keeps selected only",
      len(win.viewport.hidden_nodes) == len(nodes) - 1
      and win.viewport.is_node_visible(nodes[0])
      and not win.viewport.is_node_visible(nodes[1]))
win.activate_all()
check("activate all restores visibility",
      not win.viewport.hidden_nodes and not win.viewport.hidden_elements)
win.viewport.select_nodes(nodes[:1])
win.deactivate_selection()
check("deactivate hides selected",
      nodes[0] in win.viewport.hidden_nodes)
win.activate_all()
check("quick toolbar has visibility actions",
      all(action in win.quick_toolbar.actions()
          for action in (win.a_activate, win.a_deactivate, win.a_activate_all)))

print("== keyboard selection ==")
hidden_node = next(iter(win.project.nodes))
win.viewport.select_nodes([hidden_node])
win.deactivate_selection()
win.viewport.clear_selection()
QTest.keyClick(win.viewport, Qt.Key_A, Qt.ControlModifier)
expected_nodes = {t for t in win.project.nodes if win.viewport.is_node_visible(t)}
expected_elements = {t for t in win.project.elements
                     if win.viewport.is_element_visible(t)}
check("Ctrl+A selects visible nodes only",
      win.viewport.sel_nodes == expected_nodes
      and hidden_node not in win.viewport.sel_nodes)
check("Ctrl+A selects visible elements only",
      win.viewport.sel_elements == expected_elements)
win.activate_all()

print("== table clipboard ==")
grid = QTableWidget(3, 3)
for gr in range(3):
    for gc in range(3):
        grid.setItem(gr, gc, QTableWidgetItem(f"{gr}{gc}"))
grid.show()
app.processEvents()
grid.setRangeSelected(QTableWidgetSelectionRange(0, 1, 1, 2), True)
QApplication.clipboard().clear()
QTest.keyClick(grid, Qt.Key_C, Qt.ControlModifier)
check("Ctrl+C copies only selected cells",
      QApplication.clipboard().text() == "01\t02\n11\t12",
      f"({QApplication.clipboard().text()!r})")
grid.deleteLater()

print("== tcl import and script console ==")
from app import opsgen, tcl
from app.console import ScriptConsoleDialog
exported = opsgen.export_tcl(win.project)
imported, info = tcl.import_text(exported)
check("Tcl import round trip",
      info["nodes"] == len(win.project.nodes)
      and info["elements"] == len(win.project.elements), f"({info})")
check("Tcl import keeps supports",
      sum(1 for n in imported.nodes.values() if any(n.support))
      == sum(1 for n in win.project.nodes.values() if any(n.support)))
check("import Tcl in nine-dot menu",
      win.a_import_tcl in win.ribbon.app_menu.actions())
console = ScriptConsoleDialog(win.project)
console.language.setCurrentIndex(console.language.findData("tcl"))
console.editor.setPlainText("wipe\nmodel BasicBuilder -ndm 3 -ndf 6\n"
                            "node 1 0 0 0\nputs console-ok")
console.run()
check("script console runs Tcl",
      "console-ok" in console.output.toPlainText())
check("script console captures Tcl model",
      console._last_project is not None
      and len(console._last_project.nodes) == 1
      and console.import_button.isEnabled())
console.language.setCurrentIndex(console.language.findData("python"))
console.editor.setPlainText("print('console-python-ok')")
console.run()
check("script console runs Python",
      "console-python-ok" in console.output.toPlainText())
console.close()

win.a_draw_element.setChecked(True)
check("draw element panel opens",
      win.viewport.draw_element_mode and not win.draw_dock.isHidden())
from app.model import Node
base = win.project.next_node()
win.project.nodes[base] = Node(base, 50000.0, 0.0, 0.0)
win.project.nodes[base + 1] = Node(base + 1, 51000.0, 0.0, 0.0)
before = len(win.project.elements)
win._draw_element_between(base, base + 1)
check("draw element creates a beam",
      len(win.project.elements) == before + 1)
win.viewport.mousePressEvent(QMouseEvent(
    QEvent.MouseButtonPress, QPointF(10, 10), QPointF(10, 10),
    Qt.RightButton, Qt.RightButton, Qt.NoModifier))
check("right click ends drawing",
      not win.viewport.draw_element_mode and win.draw_dock.isHidden()
      and not win.a_draw_element.isChecked())
win.a_draw_element.setChecked(True)
win._escape()
check("escape ends drawing",
      not win.viewport.draw_element_mode and win.draw_dock.isHidden()
      and not win.a_draw_element.isChecked())
for tag, element in list(win.project.elements.items()):
    if set(element.nodes) == {base, base + 1}:
        del win.project.elements[tag]
win.project.nodes.pop(base, None)
win.project.nodes.pop(base + 1, None)
win.refresh_all()

print("== structure wizards ==")
from app import wizards
from app.model import default_project

frame_spec = dict(kind="frame2d", mat=1, bays_x=3, bays_y=0, bay_width=6000.0,
                  bay_depth=0.0, storeys=3, storey_height=3500.0,
                  col_sec=1, beam_sec=1)
p = default_project()
counts = wizards.generate(p, frame_spec)
check("2D frame wizard geometry", counts == (16, 21) and len(p.nodes) == 16,
      f"({counts})")
check("2D frame wizard supports fixed bases",
      sum(1 for n in p.nodes.values() if all(n.support)) == 4)

p = default_project()
counts = wizards.generate(p, dict(frame_spec, kind="frame3d", bays_y=2,
                                  bay_depth=5000.0))
check("3D frame wizard geometry", counts == (48, 87), f"({counts})")

truss_spec = dict(kind="truss2d", mat=1, panels=6, panel_width=4000.0,
                  height=4000.0, width=0.0, sec=1)
p = default_project()
counts = wizards.generate(p, truss_spec)
check("2D truss wizard geometry", counts == (14, 25), f"({counts})")
check("2D truss uses truss elements and restrains out-of-plane DOF",
      all(e.kind == "truss" for e in p.elements.values())
      and all(n.support[1] and n.support[4] for n in p.nodes.values()))

p = default_project()
counts = wizards.generate(p, dict(truss_spec, kind="truss3d", width=4000.0))
check("3D truss wizard geometry", counts == (28, 88), f"({counts})")

bridge_spec = dict(kind="bridge", mat=2, spans=3, span_length=30000.0,
                   width=12000.0, girders=5, cross_spacing=5000.0,
                   girder_sec=2, cross_sec=2)
p = default_project()
counts = wizards.generate(p, bridge_spec)
check("bridge wizard geometry", counts == (95, 166), f"({counts})")
check("bridge wizard supports every girder at each pier line",
      sum(1 for n in p.nodes.values() if n.support[2]) == 20
      and sum(1 for n in p.nodes.values() if n.support[1]) == 4)
check("bridge wizard sets deck self weight", p.self_weight.get("DL") == 1.0)

print("== disconnected nodes are rejected ==")
from app import opsgen
from app.model import Node
orphan = win.project.next_node()
win.project.nodes[orphan] = Node(orphan, 99999.0, 0.0, 0.0)
try:
    opsgen.run_modal(win.project, 3)
    check("orphan nodes rejected", False)
except ValueError as exc:
    check("orphan nodes rejected", "not connected" in str(exc),
          f"({str(exc).splitlines()[-1][:60]})")
del win.project.nodes[orphan]

print("== 3D solid elements UI & workflows ==")
from app.wizard_dialog import StructureWizard
from app.results import ResultsDialog

# ElementDialog solid choices
edlg = dialogs.ElementDialog(win.project, [1, 2, 3, 4, 5, 6, 7, 8])
brick_idx = edlg.kind.findData("brick")
edlg.kind.setCurrentIndex(brick_idx)
check("ElementDialog brick hides section", not edlg.sec.isVisible())
check("ElementDialog brick spec", edlg.spec()["kind"] == "brick" and len(edlg.spec()["nodes"]) == 8)
tet_idx = edlg.kind.findData("tet")
edlg.kind.setCurrentIndex(tet_idx)
check("ElementDialog tet spec", edlg.spec()["kind"] == "tet")

# Solid block wizard dialog + generation + viewport paint & hit + properties
swiz = StructureWizard(win.project, "solid_block")
swiz.solid_kind.setCurrentIndex(swiz.solid_kind.findData("bbar_brick"))
swiz.nx.setValue(2); swiz.ny.setValue(1); swiz.nz.setValue(1)
swiz_spec = swiz.spec()
check("Solid wizard spec", swiz_spec["kind"] == "solid_block" and swiz_spec["solid_kind"] == "bbar_brick")

win.project = default_project()
win.viewport.set_project(win.project)
wizards.generate(win.project, swiz_spec)
win.viewport.set_project(win.project)
win.viewport.fit()
win.viewport.grab()  # triggers paintEvent with solid elements
win.viewport.show_extruded = True
win.viewport.grab()  # triggers _draw_extruded with solid elements
win.viewport.show_extruded = False
win.viewport.select_elements([1])
win._on_selection()
check("Properties panel shows solid volume", "Volume" in win.el_info.text() and not win.el_sec.isEnabled())

# TablesDialog round-trip preserves 8-node brick
td_solid = TablesDialog(win.project)
p_solid_rt = td_solid._collect()
check("TablesDialog preserves 8-node brick",
      len(p_solid_rt.elements) == 2 and len(p_solid_rt.elements[1].nodes) == 8
      and p_solid_rt.elements[1].kind == "bbar_brick")

# ResultsDialog displays Solid Stresses tab
sres = opsgen.run_static(win.project, "DL")
rdlg = ResultsDialog(win.project, static=sres, scenario="DL")
tab_names = [rdlg.tabs.tabText(i) for i in range(rdlg.tabs.count())]
check("ResultsDialog shows Solid Stresses tab", "Solid Stresses" in tab_names, f"({tab_names})")

print("== HollowDodecagon & CSA S6-19 Steel Design UI ==")
from app.steel_design_dialog import ElementDesignReportDialog, SteelDesignDialog

# 1. SectionDialog / SectionEditorDialog HollowDodecagon + preset
win.project = default_project()
win.viewport.set_project(win.project)
sdlg = dialogs.SectionDialog(win.project, win)
sedlg = sdlg.create_add_editor()
sedlg.show()
sedlg.tabs.setCurrentIndex(1)
idx_dd = sedlg.shape.findData("HollowDodecagon")
check("SectionEditorDialog has HollowDodecagon", idx_dd >= 0)
sedlg.shape.setCurrentIndex(idx_dd)
app.processEvents()
check("SectionEditorDialog shows dodecagon preset", not sedlg.dodecagon_preset.isHidden())
sedlg.dodecagon_preset.setCurrentIndex(1)  # 400 A/F x 9.5 mm
check("SectionEditorDialog preset sets D=400, t=9.5",
      abs(sedlg.current.d - 400.0) < 1e-6 and abs(sedlg.current.t - 9.5) < 1e-6)
check("SectionEditorDialog HollowDodecagon A=11928.29",
      abs(sedlg.current.A - 11928.29) < 0.2, f"({sedlg.current.A:.2f})")
sedlg.close()
sdlg.close()

# 2. Build a 2-element steel dodecagon cantilever pole in MainWindow
p_sd = default_project()
p_sd.materials[1].fy = 0.300
p_sd.sections[1] = Section(1, "Dodec 400x9.5", "HollowDodecagon", d=400.0, t=9.5)
p_sd.sections[1].compute()
p_sd.nodes[1] = Node(1, 0.0, 0.0, 0.0, [True] * 6)
p_sd.nodes[2] = Node(2, 0.0, 0.0, 2000.0)
p_sd.nodes[3] = Node(3, 0.0, 0.0, 4000.0)
p_sd.elements[1] = Element(1, "beam", [1, 2], 1, 1, vecxz=[1.0, 0.0, 0.0])
p_sd.elements[2] = Element(2, "beam", [2, 3], 1, 1, vecxz=[1.0, 0.0, 0.0])
from app.model import LoadCase, NodalLoad
p_sd.cases["W00N"] = LoadCase("W00N", "Wind")
p_sd.cases["W00T"] = LoadCase("W00T", "Wind")
p_sd.nodal_loads.append(NodalLoad(1, 3, "DL", [0.0, 0.0, -50.0, 0.0, 0.0, 0.0]))
p_sd.nodal_loads.append(NodalLoad(2, 3, "W00N", [25.0, 0.0, 0.0, 0.0, 0.0, 0.0]))
p_sd.nodal_loads.append(NodalLoad(3, 3, "W00T", [0.0, 12.0, 0.0, 0.0, 0.0, 0.0]))
win.project = p_sd
win._set_locked(False)
win.viewport.set_project(win.project)
win.refresh_all()

# 3. Open SteelDesignDialog, generate combos, run check, verify table + viewport + context menu
win.open_steel_design()
sdd = win.steel_design_dialog
check("SteelDesignDialog opened", sdd is not None and sdd.isVisible())
sdd._generate_combos()
check("SteelDesignDialog generated ULS/SLS combos", len(win.project.combos) >= 20,
      f"({len(win.project.combos)})")
sdd._run_check()
check("MainWindow stored steel_design_results",
      win.steel_design_results is not None and len(win.steel_design_results.elements) == 2)
check("SteelDesignDialog table populated", sdd.table.rowCount() == 2)
check("Viewport shows D/C ratios",
      win.viewport.show_design_ratios and len(win.viewport.design_ratios) == 2)
win.viewport.grab()  # wireframe D/C paintEvent
win.viewport.show_extruded = True
win.viewport.grab()  # extruded D/C paintEvent
win.viewport.show_extruded = False

# 4. Element report dialog from table
sdd.table.selectRow(0)
check("Report button enabled on row select", sdd.report_btn.isEnabled())
rep_dlg = ElementDesignReportDialog(win.steel_design_results.elements[1],
                                    win.steel_design_results.config, win)
check("ElementDesignReportDialog renders HTML",
      "CSA S6-19" in rep_dlg.browser.toPlainText() and "Element 1" in rep_dlg.browser.toPlainText())
rep_dlg.close()

# 5. Context menu includes CSA S6-19 Design Report for checked element
captured_actions = []
orig_qmenu = mainwindow.QMenu
class _FakeMenu(orig_qmenu):
    def exec(self, *a, **k):
        captured_actions.extend(act.text() for act in self.actions())
        return None
mainwindow.QMenu = _FakeMenu
try:
    win._viewport_context_menu("element", 1, win.viewport.rect().center())
finally:
    mainwindow.QMenu = orig_qmenu
check("Context menu has CSA S6-19 Design Report action",
      any("CSA S6-19 Design Report" in t for t in captured_actions),
      f"({captured_actions})")
sdd.close()

print("== Draw Shell & Draw Solid UI ==")
win._set_locked(False)
node_elem_actions = [b.defaultAction()
                     for b in win.ribbon._pages[2].findChildren(QToolButton)]
check("Node/Element tab has Draw Truss, Draw Shell and Draw Solid",
      win.a_draw_truss in node_elem_actions
      and win.a_draw_shell in node_elem_actions
      and win.a_draw_solid in node_elem_actions)

p_tr = default_project()
p_tr.nodes[1] = Node(1, 0.0, 0.0, 0.0, [True] * 6)
p_tr.nodes[2] = Node(2, 1000.0, 0.0, 0.0)
win.project = p_tr
win.viewport.set_project(win.project)
win.a_draw_truss.setChecked(True)
check("Draw Truss mode sets 2-node truss",
      win.viewport.draw_element_mode and win.viewport.draw_mode_kind == "truss"
      and win.viewport.draw_required_nodes == 2
      and not win.draw_truss_behavior.isHidden())
win.draw_truss_behavior.setCurrentIndex(win.draw_truss_behavior.findData("tension"))
win._draw_element_between(1, 2)
tr_el = next(iter(win.project.elements.values()))
check("Draw Truss creates tension-only truss element",
      tr_el.kind == "truss" and tr_el.behavior == "tension")

win.a_draw_shell.setChecked(True)
check("Draw Shell mode sets 4-node shell",
      win.viewport.draw_element_mode and win.viewport.draw_mode_kind == "shell"
      and win.viewport.draw_required_nodes == 4
      and not win.draw_thickness.isHidden() and win.draw_section.isHidden())

p_draw = default_project()
p_draw.nodes[1] = Node(1, 0.0, 0.0, 0.0, [True] * 6)
p_draw.nodes[2] = Node(2, 1000.0, 0.0, 0.0)
p_draw.nodes[3] = Node(3, 1000.0, 1000.0, 0.0)
p_draw.nodes[4] = Node(4, 0.0, 1000.0, 0.0)
p_draw.nodes[5] = Node(5, 0.0, 0.0, 1000.0)
win.project = p_draw
win.viewport.set_project(win.project)
win._refresh_draw_combos()
win._draw_multi_node_element("shell", [1, 2, 3, 4])
check("Draw Shell creates 4-node shell element",
      len(win.project.elements) == 1
      and next(iter(win.project.elements.values())).kind == "shell"
      and next(iter(win.project.elements.values())).nodes == [1, 2, 3, 4])

win.a_draw_solid.setChecked(True)
check("Draw Solid unchecks Draw Shell and sets 8-node brick",
      not win.a_draw_shell.isChecked() and win.viewport.draw_element_mode
      and win.viewport.draw_required_nodes == 8
      and not win.draw_solid_kind.isHidden())
win.draw_solid_kind.setCurrentIndex(win.draw_solid_kind.findData("tet"))
check("Draw Solid switching to tet sets 4 nodes",
      win.viewport.draw_mode_kind == "tet" and win.viewport.draw_required_nodes == 4)

win.viewport.draw_nodes = [1, 2, 3]
QTest.keyClick(win.viewport, Qt.Key_Backspace)
check("Backspace removes last picked draw node", win.viewport.draw_nodes == [1, 2])
win.viewport.grab()  # renders multi-node drawing preview

win._draw_multi_node_element("tet", [1, 3, 2, 5])  # inverted order -> auto-flipped
tet_el = win.project.elements[2]
check("Draw Solid creates positive-volume tet",
      tet_el.kind == "tet" and win.project.element_signed_volume(tet_el) > 0)

QTest.keyClick(win.viewport, Qt.Key_Escape)
check("Escape cancels Draw Solid mode",
      not win.viewport.draw_element_mode and not win.a_draw_solid.isChecked()
      and win.draw_dock.isHidden())

# ========================================================================= #
# CSA S6-19 Aluminum, Concrete, Timber Design Dialogs & Timber Material UI
# ========================================================================= #
from app.dialogs import MaterialDialog
from app.tools_dialogs import MomentCurvatureDialog
from app.model import ElementLoad, LoadCase, LoadCombination, Material, Section

# 1. MaterialDialog template menu, category-specific visibility, auto-G, and Rebar
mdlg = MaterialDialog(win.project, win)
mdlg.show()
app.processEvents()
menu_cats = [a.data() for a in mdlg.add_menu.actions()]
check("MaterialDialog New menu has all 6 templates & no redundant Material dropdown",
      menu_cats == ["Steel", "Concrete", "Aluminum", "Timber", "Rebar", "Custom"]
      and not hasattr(mdlg, "category"),
      f"got {menu_cats}")

# Steel template: fy=350 MPa, fu=480 MPa, E=200 GPa, auto G, no fc shown
mdlg._add_template("Steel")
app.processEvents()
check("MaterialDialog Steel defaults & hides concrete/timber fields",
      mdlg.current is not None and mdlg.current.effective_category() == "Steel"
      and abs(mdlg.current.fy - 0.350) < 1e-6
      and abs(mdlg.current.fu - 0.480) < 1e-6
      and abs(mdlg.current.E - 200.0) < 1e-6
      and mdlg.rho.suffix().strip().startswith("kg/")
      and abs(mdlg.rho.value() - UNITS.density(7.85e-9)) < 1e-3
      and mdlg.fy.isVisible() and mdlg.fu.isVisible()
      and mdlg.nu.isVisible() and mdlg.G_display.isVisible()
      and not mdlg.fc.isVisible() and not mdlg.epsc0.isVisible()
      and not mdlg.aluminum_box.isVisible() and not mdlg.timber_box.isVisible())
# Auto-G updates when Poisson's ratio changes
g_before = mdlg.G_display.text()
mdlg.nu.setValue(0.25)
app.processEvents()
check("MaterialDialog auto-G updates when nu changes",
      mdlg.G_display.text() != g_before
      and abs(mdlg.current.G - (200.0 / (2.0 * 1.25))) < 1e-6)

# Concrete template: fc', Ec, fcr, Concrete02 params visible; fy/fu hidden
mdlg._add_template("Concrete")
app.processEvents()
check("MaterialDialog Concrete shows fc'/Ec & hides steel fields",
      mdlg.current is not None and mdlg.current.effective_category() == "Concrete"
      and abs(mdlg.current.fc - 0.035) < 1e-6
      and mdlg.fc.isVisible() and mdlg.ft.isVisible()
      and mdlg.epsc0.isVisible() and not hasattr(mdlg, "_auto_ec_btn")
      and not mdlg.fy.isVisible() and not mdlg.fu.isVisible()
      and not mdlg.b.isVisible() and not mdlg.timber_box.isVisible())

# Aluminum template: Fy/Fu/E=70 GPa/nu=0.33 + HAZ alloy box; fc hidden
mdlg._add_template("Aluminum")
app.processEvents()
check("MaterialDialog Aluminum shows alloy/HAZ props & hides concrete fields",
      mdlg.current is not None and mdlg.current.effective_category() == "Aluminum"
      and abs(mdlg.current.E - 70.0) < 1e-6
      and abs(mdlg.current.fy - 0.240) < 1e-6
      and abs(mdlg.current.fu - 0.260) < 1e-6
      and mdlg.fy.isVisible() and mdlg.fu.isVisible()
      and mdlg.aluminum_box.isVisible()
      and not mdlg.fc.isVisible() and not mdlg.timber_box.isVisible())

# Timber template: Timber box visible; nu/fc/fy hidden
n_before = len(mdlg.materials)
mdlg._add_timber()
app.processEvents()
check("MaterialDialog Timber adds Timber material & hides metal/concrete fields",
      len(mdlg.materials) == n_before + 1
      and mdlg.current is not None and mdlg.current.kind == "Timber"
      and mdlg.timber_box.isVisible()
      and not mdlg.nu.isVisible() and not mdlg.fc.isVisible()
      and not mdlg.fy.isVisible() and not mdlg.aluminum_box.isVisible()
      and "0.065" in mdlg.G_display.text())

# Rebar template: fy=400 MPa, fu=540 MPa, Es=200 GPa, Steel02 + eps_su; fc hidden
mdlg._add_template("Rebar")
app.processEvents()
check("MaterialDialog Rebar defaults fy=400 MPa & shows rebar fields only",
      mdlg.current is not None and mdlg.current.effective_category() == "Rebar"
      and mdlg.current.kind == "Steel02"
      and abs(mdlg.current.fy - 0.400) < 1e-6
      and abs(mdlg.current.fu - 0.540) < 1e-6
      and abs(mdlg.current.E - 200.0) < 1e-6
      and mdlg.rho.suffix().strip().startswith("kg/")
      and abs(mdlg.rho.value() - UNITS.density(7.85e-9)) < 1e-3
      and mdlg.fy.isVisible() and mdlg.fu.isVisible()
      and mdlg.b.isVisible() and mdlg.eps_su.isVisible()
      and not mdlg.fc.isVisible() and not mdlg.timber_box.isVisible()
      and not mdlg.aluminum_box.isVisible())

# Custom template: basic steel-like editable fields, no concrete/timber/aluminum boxes
mdlg._add_template("Custom")
app.processEvents()
check("MaterialDialog Custom shows basic steel-like fields only",
      mdlg.current is not None and mdlg.current.effective_category() == "Custom"
      and mdlg.E.isVisible() and mdlg.nu.isVisible() and mdlg.G_display.isVisible()
      and mdlg.rho.isVisible() and mdlg.fy.isVisible() and mdlg.fu.isVisible()
      and not mdlg.fc.isVisible() and not mdlg.eps_su.isVisible()
      and not mdlg.aluminum_box.isVisible() and not mdlg.timber_box.isVisible())
mdlg.close()

# 2. MomentCurvatureDialog includes CSA S6-19 P-M Interaction tab
mcdlg = MomentCurvatureDialog(win.project, [], win)
check("MomentCurvatureDialog has P-M Interaction tab",
      any("P-M" in mcdlg.tabs.tabText(i) for i in range(mcdlg.tabs.count())))
mcdlg._calculate()
check("MomentCurvatureDialog computes P-M-M interaction result",
      mcdlg.pmm_result is not None and mcdlg.pmm_result.p_r_max > 0.0)
mcdlg.close()

# 3. CSA S6-19 Aluminum, Concrete, and Timber design dialogs open & run cleanly
for label, open_fn, attr_dlg, mat_obj, sec_obj in (
    ("Aluminum", win.open_aluminum_design, "aluminum_design_dialog",
     Material(1, "Aluminum 6061-T6", "Elastic", E=70.0, nu=0.33, rho=2.7e-9, fy=0.240),
     Section(1, "Al-I250", "I-Shape", b=150.0, h=250.0, tw=8.0, tf=12.0)),
    ("Concrete", win.open_concrete_design, "concrete_design_dialog",
     Material(1, "Concrete C35", "Concrete02", E=30.0, nu=0.2, rho=2.4e-9, fc=0.035),
     Section(1, "RC 350x600", "Rectangle", b=350.0, h=600.0)),
    ("Timber", win.open_timber_design, "timber_design_dialog",
     Material(1, "Timber D.Fir-L", "Timber", E=12.0, nu=0.3, rho=5.5e-10),
     Section(1, "Tim 200x400", "Rectangle", b=200.0, h=400.0)),
):
    p_d = default_project()
    p_d.materials = {1: mat_obj}
    sec_obj.compute()
    p_d.sections = {1: sec_obj}
    p_d.nodes[1] = Node(1, 0.0, 0.0, 0.0, [True, True, True, True, False, False])
    p_d.nodes[2] = Node(2, 4000.0, 0.0, 0.0, [False, True, True, True, False, False])
    p_d.elements[1] = Element(1, "beam", [1, 2], 1, 1)
    p_d.cases = {"ULS": LoadCase("ULS", "Live")}
    p_d.elem_loads = [ElementLoad(1, 1, "ULS", "uniform", "Global Z", -0.015)]
    p_d.combos = {"ULS1": LoadCombination("ULS1", [("ULS", 1.0)])}
    win.project = p_d
    win.static_cache.clear()
    win.viewport.set_project(win.project)
    open_fn()
    dlg = getattr(win, attr_dlg)
    dlg._run_check()
    check(f"{label}DesignDialog runs and populates table",
          dlg.results is not None and dlg.table.rowCount() == 1
          and win.viewport.show_design_ratios and 1 in win.viewport.design_ratios)
    dlg.close()

# 4. Context-aware Studio Help (Tools button, F1 shortcut, OpenSees docs URL)
from app.faq import DOCS as _OPS_DOCS
from app.help_dialog import HelpDialog, resolve_help_topic
check("OpenSees Help points to accessible OpenSeesDocumentation (not 403 wiki)",
      "opensees.github.io/OpenSeesDocumentation" in _OPS_DOCS
      and "berkeley.edu/wiki" not in _OPS_DOCS)
tools_page2 = win.ribbon._pages[10]
tools_acts2 = [b.defaultAction() for b in tools_page2.findChildren(QToolButton)]
check("Tools tab includes Studio Help button with F1 shortcut",
      win.a_studio_help in tools_acts2
      and win.a_studio_help.shortcut().toString() == "F1")
mdlg_h = MaterialDialog(win.project, win)
tid_m, _ = resolve_help_topic(mdlg_h, win)
check("Context-aware help resolves MaterialDialog -> materials", tid_m == "materials")
mdlg_h.show()
app.processEvents()
QTest.keyClick(mdlg_h, Qt.Key_F1)
app.processEvents()
opened_help = win._f1_filter._open_help
check("Pressing F1 inside MaterialDialog opens HelpDialog on materials topic",
      isinstance(opened_help, HelpDialog)
      and opened_help.current_topic_id == "materials"
      and opened_help.isVisible())
if opened_help is not None:
    opened_help.close()
mdlg_h.close()
sd_h = dialogs.SectionDialog(win.project, win)
check("Context-aware help resolves SectionDialog -> sections",
      resolve_help_topic(sd_h, win)[0] == "sections")
sd_h.close()
hd = HelpDialog("overview", parent=win)
hd.search.setText("hankinson")
app.processEvents()
check("HelpDialog search filters topics cleanly",
      not hd._items_by_id["timber_design"].isHidden()
      and hd._items_by_id["nodes"].isHidden())
hd.close()

# ---- Moving Load Manager (3-step workflow) & Element Renumbering UI ----
from app.moving_load_dialog import MovingLoadDialog  # noqa: E402
from app.model import Lane as _Lane  # noqa: E402
check("Node/Element tab has Renumber action", hasattr(win, "a_renumber"))

# Build a small 2-girder bridge project for RenumberDialog & MovingLoadDialog 3D verification
p_ml = default_project()
p_ml.nodes.clear(); p_ml.elements.clear(); p_ml.lanes.clear()
p_ml.nodal_loads.clear(); p_ml.elem_loads.clear()
p_ml.nodes[1] = Node(1, 0, 0, 0, [True, True, True, False, False, False])
p_ml.nodes[2] = Node(2, 5000, 0, 200)
p_ml.nodes[3] = Node(3, 10000, 0, 0, [False, True, True, False, False, False])
p_ml.nodes[4] = Node(4, 0, 3000, 0, [True, True, True, False, False, False])
p_ml.nodes[5] = Node(5, 5000, 3000, 200)
p_ml.nodes[6] = Node(6, 10000, 3000, 0, [False, True, True, False, False, False])
p_ml.elements[1] = Element(1, "beam", [1, 2], 1, 1)
p_ml.elements[2] = Element(2, "beam", [2, 3], 1, 1)
p_ml.elements[3] = Element(3, "beam", [4, 5], 1, 1)
p_ml.elements[4] = Element(4, "beam", [5, 6], 1, 1)
p_ml.elements[5] = Element(5, "beam", [2, 5], 1, 1)

rdlg = dialogs.RenumberDialog(p_ml, selected_elements=[1, 2, 3, 4], parent=win)
check("RenumberDialog builds preview rows", rdlg.preview_table.rowCount() >= 2)
check("Context-aware help resolves RenumberDialog -> modify",
      resolve_help_topic(rdlg, win)[0] == "modify")
rdlg.close()
ml_vp = Viewport(win)
ml_vp.set_project(p_ml)
mld = MovingLoadDialog(p_ml, selected_elements=[1, 2, 5], viewport=ml_vp, initial_step=0, parent=win)
check("MovingLoadDialog has 3 guided steps", mld.tabs.count() == 3)
check("MovingLoadDialog Step 1 starts with empty vehicle list", len(mld.vehicles) == 0)
check("MovingLoadDialog Step 1 button is Add Vehicle", mld.veh_save_btn.text() == "Add Vehicle")
mld._veh_apply()
check("MovingLoadDialog Step 1 adds vehicle from right controls", len(mld.vehicles) == 1)
check("MovingLoadDialog Step 3 has no wood DLA checkbox or embedded results",
      not hasattr(mld, "case_wood_dla") and not hasattr(mld, "res_table"))
check("MovingLoadDialog hides Manual DLA when Auto DLA is selected",
      mld.case_dla_override.isHidden() and not mld.case_dla_mult.isHidden())
mld.case_dla_mode.setCurrentIndex(1)
check("MovingLoadDialog shows Manual DLA when Manual Override is selected",
      not mld.case_dla_override.isHidden() and not mld.case_dla_mult.isHidden())
mld.case_dla_mode.setCurrentIndex(0)
check("Context-aware help resolves MovingLoadDialog -> live_load",
      resolve_help_topic(mld, win)[0] == "live_load")
mld.tabs.setCurrentIndex(1)
mld._lane_pick_elements()
check("MovingLoadDialog Step 2 auto-sorts branched girder elements",
      mld._lane_elements == [1, 2])
mld.lane_offset.setValue(1.5)
mld._lane_apply()
check("MovingLoadDialog Step 2 live 3D viewport preview updates",
      ml_vp.lane_preview is not None and abs(ml_vp.lane_preview.offset - 1500.0) < 1e-6)
mld.tabs.setCurrentIndex(2)
mld._sc_add()
mld._case_save()
mld._sync_working_data_to_project()
mld.close()
mld.deleteLater()
check("MovingLoadDialog clears viewport preview on close", ml_vp.lane_preview is None)

from app.runcontrol import RunControlDialog  # noqa: E402
rc_dlg = RunControlDialog(p_ml, "DL", win)
check("RunControlDialog enables Moving load analysis when case exists",
      "moving_load" in rc_dlg.selected() and rc_dlg.moving_load_case() != "")
rc_dlg.close()
rc_dlg.deleteLater()
ml_vp.deleteLater()
del rdlg, mld, rc_dlg, ml_vp
app.processEvents()

print()
if FAILS:
    print("FAILURES:", FAILS)
    sys.exit(1)
print("ALL GUI TESTS PASSED")
