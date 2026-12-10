"""Context-aware offline User Manual and F1 help viewer for OpenSees Studio."""

from __future__ import annotations

import html
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QEvent, QObject, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QSplitter, QTextBrowser,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout,
                               QWidget)

from . import theme
from .faq import COMMAND_MANUAL, DOCS, OPENSEESPY
from .version import APP_VERSION


@dataclass(frozen=True)
class HelpTopic:
    topic_id: str
    category: str
    title: str
    keywords: str
    body_html: str


# --------------------------------------------------------------------------- #
# Help content (structured by workflow category)
# --------------------------------------------------------------------------- #
HELP_TOPICS: Tuple[HelpTopic, ...] = (
    HelpTopic(
        "overview",
        "Getting Started",
        "Overview & 3D Viewport",
        "start overview interface viewport orbit pan zoom select units lock",
        """
        <p><b>OpenSees Studio</b> is a 3D graphical modeler, structural analysis environment,
        and CSA S6-19 design workspace powered by <b>OpenSeesPy</b>.</p>
        <h3>Typical Workflow</h3>
        <ol>
          <li><b>Build geometry</b> using <a href="help://wizards">Structure Wizards</a>,
              <a href="help://nodes">Nodes</a>, <a href="help://elements">Elements / Draw Mode</a>,
              or <a href="help://meshing">Shell &amp; Solid Meshing</a>.</li>
          <li><b>Define properties</b> in the <a href="help://materials">Material Library</a>
              and <a href="help://sections">Section Properties</a> dialogs.</li>
          <li><b>Assign restraints</b> via <a href="help://supports">Supports</a>,
              <a href="help://springs_constraints">Springs / Rigid Links / EqualDOF</a>, or
              <a href="help://devices">Bearings &amp; Dampers</a>.</li>
          <li><b>Apply loads</b> using <a href="help://load_cases">Load Cases, Nodal/Element Loads &amp; Combinations</a>
              or <a href="help://live_load">Bridge Live Load</a>.</li>
          <li><b>Solve</b> via <a href="help://static_modal">Static / Modal Analysis</a>,
              <a href="help://pushover">Pushover</a>, or <a href="help://dynamic">Time History / Response Spectrum</a>.</li>
          <li><b>Inspect &amp; Design</b> using <a href="help://results">Results &amp; Diagrams</a> and
              CSA S6-19 <a href="help://steel_design">Steel</a>, <a href="help://aluminum_design">Aluminum</a>,
              <a href="help://concrete_design">Concrete</a>, and <a href="help://timber_design">Timber</a> checks.</li>
        </ol>
        <h3>3D Viewport Navigation</h3>
        <table>
          <tr><th>Action</th><th>Mouse / Key</th></tr>
          <tr><td>Select / Box-select</td><td>Left-click or Left-drag</td></tr>
          <tr><td>Orbit 3D view</td><td>Right-drag or Shift + Left-drag</td></tr>
          <tr><td>Pan view</td><td>Middle-drag (or Pan mode on quick view toolbar)</td></tr>
          <tr><td>Zoom</td><td>Mouse wheel</td></tr>
          <tr><td>Fit model</td><td>Fit button on vertical view toolbar</td></tr>
        </table>
        <h3>Units &amp; Model Lock</h3>
        <ul>
          <li>Models are stored internally in <b>kN, mm, tonne, s</b>. Switch display units
              (e.g. <code>kN, m, kg/m³</code> or <code>kip, ft</code>) in the status bar at any time.</li>
          <li>After analysis, the model is automatically <b>locked</b> so results stay consistent.
              Press <b>Ctrl+L</b> (or click Unlock on the Results tab) to edit again.</li>
        </ul>
        """,
    ),
    HelpTopic(
        "shortcuts",
        "Getting Started",
        "Keyboard Shortcuts",
        "keyboard shortcuts hotkeys f1 f5 f6 f7 ctrl+l keys",
        """
        <table>
          <tr><th>Shortcut</th><th>Command</th></tr>
          <tr><td><code>F1</code></td><td>Open context-aware User Manual (works inside any dialog)</td></tr>
          <tr><td><code>N</code></td><td>Create Nodes dialog</td></tr>
          <tr><td><code>E</code></td><td>Create Elements dialog</td></tr>
          <tr><td><code>C</code></td><td>Copy / Move selected nodes and elements</td></tr>
          <tr><td><code>M</code></td><td>Mirror selected geometry</td></tr>
          <tr><td><code>S</code></td><td>Assign nodal Supports</td></tr>
          <tr><td><code>L</code></td><td>Assign Nodal Loads</td></tr>
          <tr><td><code>K</code></td><td>Edit Load Combinations</td></tr>
          <tr><td><code>T</code></td><td>Open Model Tables spreadsheet editor</td></tr>
          <tr><td><code>F5</code></td><td>Run Analysis (Static / Modal / Pushover / Dynamic)</td></tr>
          <tr><td><code>F6</code></td><td>Run Modal Analysis</td></tr>
          <tr><td><code>F7</code></td><td>Open Results Tables</td></tr>
          <tr><td><code>Ctrl+L</code></td><td>Lock / Unlock model after analysis</td></tr>
          <tr><td><code>Ctrl+A</code></td><td>Select all visible nodes or elements</td></tr>
          <tr><td><code>Ctrl+Z / Ctrl+Y</code></td><td>Undo / Redo</td></tr>
          <tr><td><code>Esc</code></td><td>Cancel active Draw / Orbit / Pan mode</td></tr>
        </table>
        """,
    ),
    HelpTopic(
        "nodes",
        "Geometry & Modeling",
        "Creating & Editing Nodes",
        "node coordinates repeat spacing tags",
        """
        <p>Open <b>Node/Element &gt; New Nodes</b> (shortcut <code>N</code>) to add one or more nodes.</p>
        <ul>
          <li>Enter coordinates <b>X, Y, Z</b> in the current display length unit.</li>
          <li>Use <b>Number of nodes</b> with <b>&Delta;X, &Delta;Y, &Delta;Z</b> spacing to generate
              a regularly spaced line of nodes in one step.</li>
          <li>Node tags are assigned automatically. Existing nodes can be edited in bulk via
              <a href="help://modify">Model Tables (T)</a> or replicated with Copy/Move and Mirror.</li>
        </ul>
        """,
    ),
    HelpTopic(
        "elements",
        "Geometry & Modeling",
        "Elements & Draw Mode",
        "beam truss cable forceBeamColumn dispBeamColumn shell brick tet draw vecxz",
        """
        <p>Create elements either via <b>Batch Element (E)</b> (select nodes first) or interactively
        using <b>Draw Beam / Draw Truss / Draw Shell / Draw Solid</b> on the <b>Node/Element</b> tab.</p>
        <h3>Supported Element Types</h3>
        <ul>
          <li><b>Beam (elasticBeamColumn)</b>: 2-node 3D linear-elastic frame member.</li>
          <li><b>Truss / Tension-only / Compression-only / Cable (corotTruss)</b>: 2-node axial members.</li>
          <li><b>Nonlinear Frame (forceBeamColumn / dispBeamColumn)</b>: 2-node fiber-section frame
              with selectable integration (Lobatto, Legendre, NewtonCotes, Radau).</li>
          <li><b>Shell (ShellMITC4, ShellDKGQ, ShellNLDKGQ, ShellDKGT, ShellNLDKGT)</b>: 4-node quad
              or 3-node triangle plate/shell elements.</li>
          <li><b>3D Solids (stdBrick, bbarBrick, SSPbrick, FourNodeTetrahedron)</b>: 8-node hexahedral
              bricks or 4-node tetrahedra using <code>ElasticIsotropic</code>.</li>
        </ul>
        <h3>Beam Orientation (<code>vecxz</code>)</h3>
        <p>By default, <b>Automatic</b> uses global <code>+Z</code> for horizontal/inclined members
        and global <code>+X</code> for vertical columns. Uncheck Automatic to specify a custom
        <code>vecxz</code> vector.</p>
        <p>In <b>Draw Mode</b>, press <code>Backspace</code> to undo the last picked node, right-click
        to finish a chain, or <code>Esc</code> to exit drawing.</p>
        """,
    ),
    HelpTopic(
        "wizards",
        "Geometry & Modeling",
        "Structure Wizards",
        "wizard frame 2d 3d truss bridge girder solid block generator",
        """
        <p>The <b>Structure</b> tab provides parametric generators for rapid model creation:</p>
        <ul>
          <li><b>2D Frame / 3D Frame</b>: Configurable bays, bay widths, storeys, storey heights,
              base fixity, and member sections.</li>
          <li><b>2D Truss / 3D Space Truss</b>: Warren/Pratt/Howe topologies with out-of-plane
              restraints automatically applied for 2D trusses.</li>
          <li><b>Multi-Span Girder Bridge</b>: Longitudinal spans, girder spacing, diaphragms,
              deck slab/grillage, pier supports, and optional traffic lanes.</li>
          <li><b>Solid Block</b>: Generates structured 3D brick (8-node) or tetrahedral (4-node)
              solid meshes with base restraints.</li>
        </ul>
        """,
    ),
    HelpTopic(
        "meshing",
        "Geometry & Modeling",
        "Meshing, Subdivide & Intersect",
        "mesh shell solid block2d block3d quad tri subdivide intersect split",
        """
        <h3>Shell Meshing</h3>
        <p>Open <b>Node/Element &gt; Mesh Shell</b> to mesh selected shells or create a new
        rectangular patch in the XY, XZ, or YZ plane using:</p>
        <ul>
          <li><b>Structured Quad (OpenSees <code>block2D</code>)</b>: <code>nx &times; ny</code> quad grid.</li>
          <li><b>Mapped Quad (<code>mesh('quad')</code>)</b> or <b>Unstructured Tri (<code>mesh('tri')</code>)</b>: target mesh size.</li>
          <li><b>Structured Tri</b>: Diagonal-split triangular mesh.</li>
        </ul>
        <h3>Solid Meshing</h3>
        <p>Open <b>Node/Element &gt; Mesh Solid</b> to generate structured brick blocks
        (<code>block3D</code>) or refine existing bricks into 5-tet (Kuhn), 6-tet (Freudenthal),
        or 1&rarr;8 tetrahedral refinements.</p>
        <h3>Subdivide &amp; Intersect</h3>
        <ul>
          <li><b>Subdivide</b>: Splits selected 2-node beams/trusses into equal segments and carries
              element loads onto the new segments.</li>
          <li><b>Intersect</b>: Finds 3D crossing frame elements and inserts shared intersection nodes
              so members connect properly.</li>
        </ul>
        """,
    ),
    HelpTopic(
        "modify",
        "Geometry & Modeling",
        "Copy, Move, Mirror & Model Tables",
        "copy move mirror replicate tables spreadsheet csv excel",
        """
        <ul>
          <li><b>Copy / Move (C)</b>: Translate selected nodes (and optionally connected elements)
              by <code>(&Delta;X, &Delta;Y, &Delta;Z)</code> for any number of repetitions.</li>
          <li><b>Mirror (M)</b>: Reflect selected geometry across an XY, XZ, or YZ plane at a
              chosen coordinate offset.</li>
          <li><b>Model Tables (T)</b>: Edit every node, support, material, section, element,
              load case, nodal load, element load, and combination in a tabbed spreadsheet with
              <code>Ctrl+C</code> / <code>Ctrl+V</code> clipboard support.</li>
        </ul>
        """,
    ),
    HelpTopic(
        "materials",
        "Properties",
        "Material Library & Templates",
        "material steel concrete aluminum timber rebar custom density kg/m3 poisson shear modulus G",
        """
        <p>Open <b>Properties &gt; Materials</b> to manage structural materials.</p>
        <h3>Adding a Material</h3>
        <p>Click <b>New</b> and select a template from the dropdown menu. Only the properties
        relevant to that material type are displayed:</p>
        <ul>
          <li><b>Steel</b>: <code>E = 200 GPa</code>, <code>&nu; = 0.30</code>, auto-calculated
              <code>G = E / 2(1+&nu;)</code>, density <code>7850 kg/m³</code>, <code>fy = 350 MPa</code>,
              <code>fu = 480 MPa</code>. Supports <code>Elastic</code>, <code>ElasticPP</code>, and <code>Steel02</code>.</li>
          <li><b>Concrete</b>: <code>f'c = 35 MPa</code>, <code>Ec</code>, <code>&nu; = 0.20</code>,
              auto <code>G</code>, density <code>2400 kg/m³</code>, cracking strength <code>fcr</code>,
              and <code>Concrete02</code> stress-strain parameters (<code>&epsilon;c0, f'cu, &epsilon;U</code>).</li>
          <li><b>Aluminum</b>: <code>E = 70 GPa</code>, <code>&nu; = 0.33</code>, density <code>2700 kg/m³</code>,
              CSA S6-19 Table 17.2 alloy preset selector (6061-T6, 6082-T6, 5083-H116, etc.),
              <code>Fy, Fu</code>, welded HAZ <code>Fwy, Fwu</code>, and heat-treated flag.</li>
          <li><b>Timber</b>: CSA S6-19 Tables 9.16&ndash;9.20 preset selector (Sawn Lumber, Glulam, SCL, Round Pile),
              <code>E50</code>, auto <code>G = 0.065&middot;E50</code> (Cl. 9.7.4), density <code>kg/m³</code>,
              and specified strengths (<code>fb+, fb-, fv, fc, fcp, ft, E05</code>).</li>
          <li><b>Rebar</b>: <code>Es = 200 GPa</code>, <code>fy = 400 MPa</code>, <code>fu = 540 MPa</code>,
              <code>Steel02</code> hardening ratio <code>b</code>, and ultimate strain <code>&epsilon;su</code>.</li>
          <li><b>Custom</b>: General editable material with steel-like inputs (<code>E, &nu;, G, &rho;, fy, fu</code>).</li>
        </ul>
        <p>All density values are displayed in <b>kg/m³</b> (or <code>kg/&lt;length&gt;³</code>) and
        converted automatically to OpenSees internal units.</p>
        """,
    ),
    HelpTopic(
        "sections",
        "Properties",
        "Section Properties & Add/Modify Section",
        "section library standard database aisc cisc W HP HSS pipe custom dodecagon value",
        """
        <p>Open <b>Properties &gt; Sections</b> to view all sections currently defined in the model
        together with a live dimensioned cross-section preview and computed properties.</p>
        <h3>Manager Actions</h3>
        <ul>
          <li><b>Add...</b>: Opens the <b>Add Section</b> popup window. Click <b>Apply</b> to add
              multiple sections without closing, or <b>OK</b> to add and close.</li>
          <li><b>Modify...</b> (or double-click any row): Edits the selected section in place.</li>
          <li><b>Copy / Delete</b>: Duplicates or removes unused sections.</li>
        </ul>
        <h3>Section Editor Tabs</h3>
        <ul>
          <li><b>Standard (DB)</b>: Choose a database (<b>CISC</b> or <b>AISC</b>), select a section
              type (<code>W, HP, M, S, HSS Rect, HSS Sq, HSS Rnd, PIPE</code>), and pick or type
              a designation in the searchable dropdown. Published <code>A, Iy, Iz, J</code> and
              dimensions are loaded automatically.</li>
          <li><b>Custom (User)</b>: Choose a parametric shape (<code>I/H, Rectangular HSS/Box,
              Round HSS/Pipe, Solid Rectangle, Solid Circle, T, L, Hollow Dodecagon, Hexagon,
              Octagon</code>) and enter only its relevant dimensions. Properties recalculate live.</li>
          <li><b>Value (General)</b>: Enter <code>A, Iy, Iz, J</code> directly for arbitrary or
              composite sections.</li>
        </ul>
        """,
    ),
    HelpTopic(
        "section_props",
        "Properties",
        "Section Property Pro Calculator",
        "section property calculator arbitrary polygon composite inertia torsion transfer",
        """
        <p>Open <b>Tools &gt; Section Property Pro</b> to compute exact geometric properties
        (<code>A, cx, cy, Ix, Iy, Ixy, principal inertias, S, r, J</code>) for arbitrary
        multi-polygon or hollow cross-sections.</p>
        <ul>
          <li>Build from presets (I, Box, Pipe, Hollow Dodecagon, T, L, Channel, Bridge Box Girder)
              or enter outer/inner polygon vertex coordinates.</li>
          <li>Click <b>Transfer to Model</b> to add the computed section directly into the project
              Section Library with its polygon outline preserved for 3D extrusion.</li>
        </ul>
        """,
    ),
    HelpTopic(
        "supports",
        "Boundary & Devices",
        "Nodal Supports & Restraints",
        "support fixed pinned roller restraint dof ux uy uz rx ry rz boundary",
        """
        <p>Select one or more nodes and open <b>Boundary &gt; Supports</b> (shortcut <code>S</code>).</p>
        <ul>
          <li>Choose quick presets (<b>Fixed</b>, <b>Pinned</b>, <b>Roller</b>, <b>Free</b>) or
              toggle individual DOFs (<code>UX, UY, UZ, RX, RY, RZ</code>).</li>
          <li>You can also drag support presets from the left Model Tree directly onto selected nodes.</li>
          <li>For 2D models in 3D space, restrain out-of-plane translations and rotations so the
              stiffness matrix is non-singular.</li>
        </ul>
        """,
    ),
    HelpTopic(
        "springs_constraints",
        "Boundary & Devices",
        "Point Springs, Rigid Links & EqualDOF",
        "spring point multilinear rigid link equaldof diaphragm constraint master slave",
        """
        <ul>
          <li><b>Point Springs</b>: Attach linear stiffnesses (<code>kx..krz</code>) or multilinear
              backbone force-displacement curves to selected nodes.</li>
          <li><b>Rigid Links / EqualDOF / Diaphragms</b>: Couple master and slave nodes via
              <code>rigidLink</code> (beam or bar) or <code>equalDOF</code> constraints on selected DOFs.</li>
        </ul>
        """,
    ),
    HelpTopic(
        "devices",
        "Boundary & Devices",
        "Bearings, Isolators & Dampers",
        "bearing elastomeric lead rubber isolator friction pendulum viscous damper zeroLength twoNodeLink",
        """
        <p>Open <b>Boundary &gt; Devices</b> to insert structural bearings, seismic isolators
        (Lead-Rubber / Elastomeric), or viscous/hysteretic dampers between pairs of nodes.</p>
        <p>Specify vertical stiffness, horizontal yield/post-yield properties or damping coefficients,
        and primary shear/axial direction.</p>
        """,
    ),
    HelpTopic(
        "load_cases",
        "Loads & Live Load",
        "Load Cases, Loads & Combinations",
        "load case nodal element uniform point self weight gravity combination factor uls sls",
        """
        <ul>
          <li><b>Load Cases</b>: Create Dead, Live, Wind, Seismic, or Other load cases. The active
              case is shown in the status bar and controls which loads are drawn in the viewport.</li>
          <li><b>Nodal Loads (L)</b>: Apply concentrated forces (<code>FX, FY, FZ</code>) and
              moments (<code>MX, MY, MZ</code>) to selected nodes.</li>
          <li><b>Element Loads</b>: Apply uniform distributed loads or point loads along selected
              frame members in Global or Local directions.</li>
          <li><b>Self Weight</b>: Assign gravity multipliers (e.g. <code>-1.0</code> in Global Z)
              to a load case; computed from material density and section area using <code>g = 9806.65 mm/s²</code>.</li>
          <li><b>Load Combinations (K)</b>: Combine load cases with linear factors, or auto-generate
              CSA S6-19 ULS/SLS combinations inside the design dialogs.</li>
        </ul>
        """,
    ),
    HelpTopic(
        "live_load",
        "Loads & Live Load",
        "Bridge Moving / Live Load, Vehicles & 3D Lanes",
        "live load bridge moving truck cl-625 bcl-625 cl-800 lane wheel envelope dla mpf renumber vertical curve transverse distribution",
        """
        <p>Use the <b>Load &gt; Live load</b> ribbon group to open the guided 3-step
        <b>Moving Load Manager</b> for CSA S6-19 bridge live-load analysis:</p>
        <ol>
          <li><b>Step 1 — Vehicles</b>: Built-in <b>CL-625</b> (50/125/125/175/150 kN),
              <b>BCL-625</b> (50/140/140/175/120 kN with 6.6–18.0 m variable spacing),
              and <b>CL-800</b> (64/160/160/224/192 kN) presets plus a Custom vehicle editor
              with live elevation and plan wheel-footprint diagrams, transverse wheel gauge
              (1.80 m), clearance width (3.00 m), and accompanying lane load (0.80×truck + 9.0 kN/m).</li>
          <li><b>Step 2 — Traffic Lanes</b>: Configure 3D lanes (straight, curved, or vertical
              crest/sag profiles with superelevation), lane width, lateral eccentricity/offset,
              wheel spacing, traffic direction (Both / Forward / Backward), and transverse
              load distribution (Auto, Multi-Girder Lever Rule, Cross-Beam, Direct 3D Shell,
              Single-Girder Eccentric Spine, or 1D Beam). Includes <b>Auto-Sort Selected Elements</b>
              (even on branched grillages), one-click <b>Renumber Path</b>, and real-time 3D
              viewport preview of the shaded lane ribbon and wheel tracks.</li>
          <li><b>Step 3 — Moving Load Cases</b>: Combine vehicles, multiple lanes, scale factors,
              min/max loaded lanes, CSA S6-19 Cl. 3.8.4.5 DLA (with Cl. 3.8.4.1(a) unfavorable
              axle neglect and Cl. 3.8.4.5.4 0.70× wood reduction), and Table 3.6 Multi-Presence
              Factors (1.00 / 0.90 / 0.80 / 0.70 / 0.60 / 0.55). Solve full 3D OpenSeesPy
              envelopes across all girders, view 3D envelopes in the viewport, or export any
              governing truck placement to a static OpenSees load case.</li>
        </ol>
        """,
    ),
    HelpTopic(
        "static_modal",
        "Analysis",
        "Static Analysis, Modal & Model Check",
        "static modal eigenvalue frequency period run analysis check model solver",
        """
        <ul>
          <li><b>Model Check</b>: Verifies connectivity, orphan nodes, missing material/section
              references, supports, and load definitions before running OpenSees.</li>
          <li><b>Static Analysis (F5)</b>: Solves any load case or combination. Displacements,
              support reactions, element end forces, and solid stresses are stored for post-processing.</li>
          <li><b>Modal Analysis (F6)</b>: Computes natural periods, frequencies, modal mass
              participation ratios, and interactive animated mode shapes. Requires non-zero
              material density so lumped nodal masses are generated.</li>
        </ul>
        """,
    ),
    HelpTopic(
        "pushover",
        "Analysis",
        "Nonlinear Pushover & Plastic Hinges",
        "pushover hinge plastic beamWithHinges backbone hysteresis ductility capacity curve",
        """
        <ol>
          <li><b>Define Hinges</b> (<b>Pushover &gt; Define Hinges</b>): Choose from 17 OpenSees
              uniaxial hysteresis models (<code>Steel02</code>, <code>Concrete02</code>,
              <code>Hysteretic</code>, <code>Pinching4</code>, <code>BoucWen</code>,
              <code>MomentBackbone</code>, etc.) or generate a backbone from
              <a href="help://moment_curvature">Moment-Curvature</a>.</li>
          <li><b>Assign Hinges</b>: Attach hinge definitions to beam/column ends with plastic hinge length <code>Lp</code>.</li>
          <li><b>Run Pushover</b>: Specify gravity load case, lateral load pattern, control node/DOF,
              target displacement, and step size to obtain the base-shear vs. roof-displacement capacity curve.</li>
        </ol>
        """,
    ),
    HelpTopic(
        "moment_curvature",
        "Analysis",
        "Moment-Curvature & CSA S6-19 P-M-M Interaction",
        "moment curvature mander park reinforced concrete column p-m p-m-m interaction diagram",
        """
        <p>Open <b>Tools &gt; Moment-Curvature</b> to analyze rectangular or circular reinforced
        concrete sections:</p>
        <ul>
          <li><b>Moment-Curvature tab</b>: Integrates Mander confined/unconfined concrete and Park
              steel fibers under axial load <code>P</code>, yielding M-&phi; curves, ductility, and
              an idealized trilinear hinge backbone ready to save into the Hinge Library.</li>
          <li><b>P-M Interaction (CSA S6-19) tab</b>: Computes factored axial-moment interaction
              envelopes (<code>&phi;c = 0.75, &phi;s = 0.90</code>, Cl. 8.8.5.6 axial caps
              <code>0.75 Po</code> tied / <code>0.80 Po</code> spiral) for strong/weak axes and
              evaluates biaxial <code>(Pf, Mfx, Mfy)</code> D/C ratios.</li>
        </ul>
        """,
    ),
    HelpTopic(
        "dynamic",
        "Analysis",
        "Time History & Response Spectrum",
        "dynamic time history ground motion peer at2 earthquake response spectrum srss cqc rayleigh",
        """
        <ul>
          <li><b>Ground Motions</b>: Load PEER NGA/AT2 records, two-column time-acceleration files,
              or single-column records, preview time histories, and compute 5%-damped elastic
              response spectra.</li>
          <li><b>Time History</b>: Configure directional scale factors, Rayleigh damping, Newmark
              integration step, and review peak responses and step-by-step animation.</li>
          <li><b>Response Spectrum</b>: Define a design spectrum (or pick a ground-motion spectrum),
              choose <b>SRSS</b> or <b>CQC</b> modal combination, and inspect combined forces and
              displacements.</li>
        </ul>
        """,
    ),
    HelpTopic(
        "results",
        "Results & Design",
        "Results Tables, Diagrams & Reactions",
        "results beam diagram moment shear axial torsion reaction deformed shape csv export",
        """
        <ul>
          <li><b>Deformed Shape</b>: Toggle amplified displacement overlays and nodal displacement labels.</li>
          <li><b>Beam Force Diagrams</b>: Plot filled diagrams for <code>Fx, Vy, Vz, Mx, My, Mz</code>
              along frame elements with value labels.</li>
          <li><b>Support Reactions</b>: Display world-scaled directional reaction arrows
              (<code>Fx, Fy, Fz, Fxyz, Mx, My, Mz, Mxyz</code>) with legend overlay.</li>
          <li><b>Results Tables (F7)</b>: Unified tables for Displacements, Reactions, Element Forces,
              Solid Stresses, and Modal Periods with one-click CSV export.</li>
        </ul>
        """,
    ),
    HelpTopic(
        "steel_design",
        "Results & Design",
        "CSA S6-19 Section 10 Steel Design",
        "steel design csa s6-19 section 10 class ltb buckling interaction d/c report",
        """
        <p>Open <b>Results / Tools &gt; Steel Design (S6-19)</b> to evaluate steel frame members
        to <b>CSA S6-19 Section 10</b>:</p>
        <ul>
          <li>Automatic Class 1&ndash;4 section classification (including Class 4 effective flange/web
              reductions and Hollow Dodecagon poles).</li>
          <li>Axial tension (Cl. 10.8), flexural/torsional compression buckling (Cl. 10.9), braced
              and unbraced LTB flexure with &omega;<sub>2</sub> (Cl. 10.10), shear buckling (Cl. 10.10.5),
              and beam-column interaction (Cl. 10.9.4).</li>
          <li>Color-coded viewport <b>D/C</b> overlays and right-click HTML design reports per element.</li>
        </ul>
        """,
    ),
    HelpTopic(
        "aluminum_design",
        "Results & Design",
        "CSA S6-19 Section 17 Aluminum Design",
        "aluminum design csa s6-19 section 17 alloy 6061 haz weld ltb buckling shear",
        """
        <p>Open <b>Results / Tools &gt; Aluminum Design (S6-19)</b> for <b>CSA S6-19 Section 17</b>
        wrought aluminum member checks:</p>
        <ul>
          <li>Built-in Table 17.2 alloy-temper catalog (6061-T6, 6082-T6, 6063-T6, 5083-H116, etc.)
              with Cl. 17.5.7 resistance factors (<code>&phi;y = 0.90, &phi;u = 0.75</code>).</li>
          <li>Heat-affected zone (HAZ) weld reductions (unwelded, transverse ends/interior,
              longitudinal welds) and local buckling / effective thickness (Cl. 17.8&ndash;17.9).</li>
          <li>Tension, compression, braced/LTB flexure, web/tube shear, and combined axial + bending
              with shear amplification (Cl. 17.10&ndash;17.14).</li>
        </ul>
        """,
    ),
    HelpTopic(
        "concrete_design",
        "Results & Design",
        "CSA S6-19 Section 8 Reinforced Concrete Design",
        "concrete design rc beam column csa s6-19 section 8 p-m-m shear ductility stirrup",
        """
        <p>Open <b>Results / Tools &gt; Concrete Design (S6-19)</b> for <b>CSA S6-19 Section 8</b>
        reinforced concrete beam and column checks:</p>
        <ul>
          <li><b>Beams</b>: Flexural resistance <code>Mr</code>, ductility/cracking checks
              (Cl. 8.8.3&ndash;8.8.4), and General / Simplified MCFT shear design (Cl. 8.9.3).</li>
          <li><b>Columns</b>: Full 3D <b>P-M-M</b> interaction surface (Cl. 8.8.5), axial caps
              (<code>0.75 Po</code> tied / <code>0.80 Po</code> spiral), slenderness magnification,
              and transverse shear resistance.</li>
          <li>Color-coded D/C overlays and detailed per-element HTML reports.</li>
        </ul>
        """,
    ),
    HelpTopic(
        "timber_design",
        "Results & Design",
        "CSA S6-19 Section 9 Timber Design",
        "timber wood glulam sawn lumber csa s6-19 section 9 flexure shear axial bearing hankinson",
        """
        <p>Open <b>Results / Tools &gt; Timber Design (S6-19)</b> for <b>CSA S6-19 Section 9</b>
        checks on Sawn Lumber, Glulam, Structural Composite Lumber (SCL), and Round Piles:</p>
        <ul>
          <li>Tables 9.16&ndash;9.20 specified strengths with automatic modification factors
              (<code>KD, KS, KT, Km, KZ, KL</code>).</li>
          <li>Flexure with lateral stability <code>KL</code> (Cl. 9.6), shear including Glulam
              5th-power integral shear <code>Vf</code> (Cl. 9.7), axial compression &amp; tension
              (Cl. 9.8&ndash;9.9), and perpendicular/inclined Hankinson bearing (Cl. 9.10).</li>
        </ul>
        """,
    ),
    HelpTopic(
        "scripting",
        "Scripting & Automation",
        "Script Console, Tcl I/O & MCP Server",
        "script console python tcl import export mcp ai agent bridge",
        """
        <ul>
          <li><b>Script Console</b> (<b>Tools &gt; Script Console</b>): Run OpenSeesPy Python or
              OpenSees Tcl scripts directly and optionally capture the generated model into the
              3D viewport.</li>
          <li><b>Export / Import Tcl</b>: Exchange OpenSees Tcl model scripts with external workflows.</li>
          <li><b>MCP AI Server</b>: The bundled <code>mcp/OpenSeesStudioMCP.exe</code> exposes
              107 Model Context Protocol tools for building models, running analyses, executing
              CSA S6-19 design checks, and controlling a live Studio GUI via <code>--bridge</code>.</li>
        </ul>
        """,
    ),
)

TOPICS_BY_ID: Dict[str, HelpTopic] = {t.topic_id: t for t in HELP_TOPICS}


# --------------------------------------------------------------------------- #
# Context-aware mapping from active dialog / ribbon tab -> topic_id
# --------------------------------------------------------------------------- #
DIALOG_TOPIC_MAP: Dict[str, str] = {
    "NodeDialog": "nodes",
    "ElementDialog": "elements",
    "SubdivideDialog": "meshing",
    "MeshShellDialog": "meshing",
    "MeshSolidDialog": "meshing",
    "CopyDialog": "modify",
    "MirrorDialog": "modify",
    "RenumberDialog": "modify",
    "TablesDialog": "modify",
    "WizardDialog": "wizards",
    "MaterialDialog": "materials",
    "SectionDialog": "sections",
    "SectionEditorDialog": "sections",
    "SectionPropertyDialog": "section_props",
    "SupportDialog": "supports",
    "PointSpringDialog": "springs_constraints",
    "ConstraintDialog": "springs_constraints",
    "DeviceDialog": "devices",
    "LoadCaseDialog": "load_cases",
    "NodalLoadDialog": "load_cases",
    "ElementLoadDialog": "load_cases",
    "SelfWeightDialog": "load_cases",
    "CombinationDialog": "load_cases",
    "MovingLoadDialog": "live_load",
    "LiveLoadDialog": "live_load",
    "LiveLoadCaseDialog": "live_load",
    "VehicleDialog": "live_load",
    "LaneDialog": "live_load",
    "RunAnalysisDialog": "static_modal",
    "AnalysisSettingsDialog": "static_modal",
    "PushoverDialog": "pushover",
    "HingeLibraryDialog": "pushover",
    "AssignHingesDialog": "pushover",
    "MomentCurvatureDialog": "moment_curvature",
    "TimeHistoryDialog": "dynamic",
    "TimeHistoryResultsDialog": "dynamic",
    "GroundMotionCatalogDialog": "dynamic",
    "GroundMotionRecordDialog": "dynamic",
    "ResponseSpectrumDialog": "dynamic",
    "ResponseSpectrumResultsDialog": "dynamic",
    "ResultsDialog": "results",
    "SteelDesignDialog": "steel_design",
    "ElementDesignReportDialog": "steel_design",
    "AluminumDesignDialog": "aluminum_design",
    "ConcreteDesignDialog": "concrete_design",
    "TimberDesignDialog": "timber_design",
    "ScriptConsoleDialog": "scripting",
    "FaqDialog": "overview",
}

RIBBON_TAB_TOPIC_MAP: Dict[str, str] = {
    "View": "overview",
    "Structure": "wizards",
    "Node/Element": "elements",
    "Properties": "materials",
    "Boundary": "supports",
    "Load": "load_cases",
    "Analysis": "static_modal",
    "Dynamic": "dynamic",
    "Pushover": "pushover",
    "Results": "results",
    "Tools": "overview",
    "Help": "overview",
}


def resolve_help_topic(widget: Optional[QWidget],
                       main_window: Optional[QWidget] = None) -> Tuple[str, str]:
    """Return ``(topic_id, context_label)`` for the currently active widget/dialog."""
    cur = widget
    while cur is not None:
        custom = cur.property("help_topic")
        if isinstance(custom, str) and custom in TOPICS_BY_ID:
            return custom, cur.windowTitle() or TOPICS_BY_ID[custom].title
        cls_name = type(cur).__name__
        if cls_name in DIALOG_TOPIC_MAP:
            tid = DIALOG_TOPIC_MAP[cls_name]
            return tid, cur.windowTitle() or TOPICS_BY_ID[tid].title
        cur = cur.parentWidget()

    # Fall back to active Ribbon tab on MainWindow when no child dialog is open
    mw = main_window
    if mw is not None and hasattr(mw, "ribbon"):
        try:
            tabs = getattr(mw.ribbon, "tabs", None)
            if tabs is not None:
                tab_name = tabs.tabText(tabs.currentIndex())
                if tab_name in RIBBON_TAB_TOPIC_MAP:
                    tid = RIBBON_TAB_TOPIC_MAP[tab_name]
                    return tid, f"{tab_name} tab"
        except Exception:
            pass
    return "overview", "OpenSees Studio"


# --------------------------------------------------------------------------- #
# HTML styling & standalone export
# --------------------------------------------------------------------------- #
_HELP_CSS = f"""
<style>
  body {{ font-family: 'Segoe UI', Arial, sans-serif; color: #1e293b; line-height: 1.48; }}
  h2 {{ color: {theme.ACCENT_DARK}; font-size: 16px; margin: 2px 0 8px 0;
        border-bottom: 1px solid #d7e3f0; padding-bottom: 4px; }}
  h3 {{ color: {theme.ACCENT_DARK}; font-size: 13px; margin: 12px 0 4px 0; }}
  p, li {{ font-size: 12px; }}
  ul, ol {{ margin-top: 4px; margin-bottom: 8px; padding-left: 20px; }}
  li {{ margin-bottom: 3px; }}
  code {{ background: #eef3f8; padding: 1px 4px; border-radius: 3px;
          font-family: Consolas, monospace; font-size: 11px; }}
  table {{ border-collapse: collapse; width: 100%; margin: 8px 0; font-size: 12px; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 5px 8px; text-align: left; }}
  th {{ background: #f1f5f9; color: {theme.ACCENT_DARK}; font-weight: 600; }}
  a {{ color: {theme.ACCENT}; text-decoration: none; }}
</style>
"""


def render_topic_html(topic: HelpTopic) -> str:
    return (
        f"{_HELP_CSS}"
        f"<div style='color:{theme.MUTED}; font-size:11px; margin-bottom:2px;'>"
        f"{html.escape(topic.category)}</div>"
        f"<h2>{html.escape(topic.title)}</h2>"
        f"{topic.body_html}"
        f"<hr style='border:none; border-top:1px solid #e2e8f0; margin-top:16px;'/>"
        f"<p style='font-size:11px; color:{theme.MUTED};'>"
        f"Official OpenSees References: "
        f"<a href='{DOCS}'>OpenSees Documentation</a> &middot; "
        f"<a href='{OPENSEESPY}'>OpenSeesPy Docs</a> &middot; "
        f"<a href='{COMMAND_MANUAL}'>Command Manual (PDF)</a></p>"
    )


def build_standalone_help_html() -> str:
    """Build a single self-contained offline HTML user manual for docs/."""
    nav_links: List[str] = []
    sections: List[str] = []
    last_cat = None
    for t in HELP_TOPICS:
        if t.category != last_cat:
            if last_cat is not None:
                nav_links.append("</ul>")
            nav_links.append(f"<div class='cat'>{html.escape(t.category)}</div><ul>")
            last_cat = t.category
        nav_links.append(f"<li><a href='#{t.topic_id}'>{html.escape(t.title)}</a></li>")
        body = t.body_html.replace('href="help://', 'href="#')
        sections.append(
            f"<section id='{t.topic_id}'>"
            f"<div class='crumb'>{html.escape(t.category)}</div>"
            f"<h2>{html.escape(t.title)}</h2>{body}</section>"
        )
    if last_cat is not None:
        nav_links.append("</ul>")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<title>OpenSees Studio {html.escape(APP_VERSION)} — User Manual</title>
<style>
  body {{ margin: 0; font-family: 'Segoe UI', Arial, sans-serif; color: #1e293b;
          display: flex; min-height: 100vh; background: #f8fafc; }}
  nav {{ width: 270px; flex-shrink: 0; background: #ffffff; border-right: 1px solid #d7e3f0;
         padding: 16px; position: sticky; top: 0; height: 100vh; overflow-y: auto; box-sizing: border-box; }}
  nav h1 {{ font-size: 16px; color: {theme.ACCENT_DARK}; margin: 0 0 4px 0; }}
  nav .ver {{ font-size: 11px; color: #64748b; margin-bottom: 12px; }}
  nav .cat {{ font-size: 11px; font-weight: 700; text-transform: uppercase; color: #475569;
              margin: 12px 0 4px 0; letter-spacing: 0.4px; }}
  nav ul {{ list-style: none; padding: 0; margin: 0; }}
  nav li {{ margin: 2px 0; }}
  nav a {{ display: block; padding: 3px 6px; border-radius: 4px; color: #1e3a5f;
           text-decoration: none; font-size: 12.5px; }}
  nav a:hover {{ background: #e8f1fb; }}
  main {{ flex: 1; padding: 24px 36px; max-width: 920px; }}
  section {{ background: #ffffff; border: 1px solid #e2e8f0; border-radius: 6px;
             padding: 18px 22px; margin-bottom: 18px; }}
  .crumb {{ font-size: 11px; color: #64748b; text-transform: uppercase; letter-spacing: 0.4px; }}
  h2 {{ color: {theme.ACCENT_DARK}; font-size: 18px; margin: 2px 0 10px 0;
        border-bottom: 1px solid #e2e8f0; padding-bottom: 6px; }}
  h3 {{ color: {theme.ACCENT_DARK}; font-size: 14px; margin: 14px 0 6px 0; }}
  p, li {{ font-size: 13.5px; line-height: 1.55; }}
  code {{ background: #eef3f8; padding: 1px 5px; border-radius: 3px;
          font-family: Consolas, monospace; font-size: 12px; }}
  table {{ border-collapse: collapse; width: 100%; margin: 10px 0; font-size: 13px; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 6px 10px; text-align: left; }}
  th {{ background: #f1f5f9; color: {theme.ACCENT_DARK}; }}
  a {{ color: {theme.ACCENT}; }}
</style>
</head>
<body>
<nav>
  <h1>OpenSees Studio</h1>
  <div class="ver">User Manual &middot; {html.escape(APP_VERSION)}</div>
  {''.join(nav_links)}
  <div class="cat">External References</div>
  <ul>
    <li><a href="{DOCS}" target="_blank">OpenSees Documentation</a></li>
    <li><a href="{OPENSEESPY}" target="_blank">OpenSeesPy Docs</a></li>
    <li><a href="{COMMAND_MANUAL}" target="_blank">Command Manual (PDF)</a></li>
  </ul>
</nav>
<main>
  {''.join(sections)}
</main>
</body>
</html>
"""


# --------------------------------------------------------------------------- #
# Interactive Help Viewer Dialog
# --------------------------------------------------------------------------- #
class HelpDialog(QDialog):
    """Two-pane searchable, context-aware User Manual for OpenSees Studio."""

    def __init__(self, topic_id: str = "overview",
                 context_label: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("OpenSees Studio — User Manual (F1)")
        self.resize(920, 640)
        self._history: List[str] = []
        self._hist_pos: int = -1
        self._items_by_id: Dict[str, QTreeWidgetItem] = {}
        self.current_topic_id: str = "overview"

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        # Context banner
        self.context_banner = QLabel()
        self.context_banner.setStyleSheet(
            f"background: #eef5fc; border: 1px solid {theme.BORDER}; border-radius: 4px;"
            f"padding: 5px 10px; color: {theme.ACCENT_DARK}; font-size: 12px;"
        )
        if context_label:
            self.context_banner.setText(f"Context help for: <b>{html.escape(context_label)}</b>")
        else:
            self.context_banner.hide()
        root.addWidget(self.context_banner)

        splitter = QSplitter(Qt.Horizontal)

        # Left pane: search + categorized table of contents
        left = QWidget()
        llay = QVBoxLayout(left)
        llay.setContentsMargins(0, 0, 0, 0)
        llay.setSpacing(6)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search help topics (e.g. material, S6-19, pushover)...")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter_topics)
        llay.addWidget(self.search)

        self.toc = QTreeWidget()
        self.toc.setHeaderHidden(True)
        self.toc.setIndentation(14)
        self.toc.currentItemChanged.connect(self._on_toc_selected)
        llay.addWidget(self.toc, 1)
        self._populate_toc()
        splitter.addWidget(left)

        # Right pane: HTML topic viewer
        self.browser = QTextBrowser()
        self.browser.setOpenLinks(False)
        self.browser.anchorClicked.connect(self._on_anchor_clicked)
        splitter.addWidget(self.browser)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)
        splitter.setSizes([255, 645])
        root.addWidget(splitter, 1)

        # Footer buttons
        footer = QHBoxLayout()
        self.back_btn = QPushButton("Back")
        self.back_btn.clicked.connect(self._go_back)
        self.fwd_btn = QPushButton("Forward")
        self.fwd_btn.clicked.connect(self._go_forward)
        ops_btn = QPushButton("OpenSees Docs")
        ops_btn.setToolTip("Open official OpenSees documentation in your browser")
        ops_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(DOCS)))
        py_btn = QPushButton("OpenSeesPy Docs")
        py_btn.setToolTip("Open official OpenSeesPy documentation in your browser")
        py_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(OPENSEESPY)))
        close_btn = QPushButton("Close")
        close_btn.setDefault(True)
        close_btn.clicked.connect(self.accept)
        footer.addWidget(self.back_btn)
        footer.addWidget(self.fwd_btn)
        footer.addSpacing(12)
        footer.addWidget(ops_btn)
        footer.addWidget(py_btn)
        footer.addStretch(1)
        footer.addWidget(close_btn)
        root.addLayout(footer)

        self.show_topic(topic_id if topic_id in TOPICS_BY_ID else "overview")

    def _populate_toc(self) -> None:
        self.toc.clear()
        self._items_by_id.clear()
        cat_items: Dict[str, QTreeWidgetItem] = {}
        for t in HELP_TOPICS:
            parent = cat_items.get(t.category)
            if parent is None:
                parent = QTreeWidgetItem([t.category])
                f = parent.font(0)
                f.setBold(True)
                parent.setFont(0, f)
                parent.setFlags(parent.flags() & ~Qt.ItemIsSelectable)
                self.toc.addTopLevelItem(parent)
                parent.setExpanded(True)
                cat_items[t.category] = parent
            child = QTreeWidgetItem([t.title])
            child.setData(0, Qt.UserRole, t.topic_id)
            parent.addChild(child)
            self._items_by_id[t.topic_id] = child

    def _filter_topics(self, text: str) -> None:
        needle = text.strip().lower()
        for i in range(self.toc.topLevelItemCount()):
            cat_item = self.toc.topLevelItem(i)
            any_visible = False
            for j in range(cat_item.childCount()):
                child = cat_item.child(j)
                tid = child.data(0, Qt.UserRole)
                topic = TOPICS_BY_ID.get(tid)
                match = (
                    not needle
                    or (topic is not None and (
                        needle in topic.title.lower()
                        or needle in topic.keywords.lower()
                        or needle in topic.body_html.lower()
                    ))
                )
                child.setHidden(not match)
                if match:
                    any_visible = True
            cat_item.setHidden(not any_visible)
            if any_visible:
                cat_item.setExpanded(True)

    def _on_toc_selected(self, current: Optional[QTreeWidgetItem], _prev) -> None:
        if current is None:
            return
        tid = current.data(0, Qt.UserRole)
        if tid and tid != self.current_topic_id:
            self.show_topic(tid)

    def _on_anchor_clicked(self, url: QUrl) -> None:
        if url.scheme() == "help":
            tid = url.host() or url.path().lstrip("/")
            if tid in TOPICS_BY_ID:
                self.show_topic(tid)
                return
        QDesktopServices.openUrl(url)

    def show_topic(self, topic_id: str, record_history: bool = True) -> None:
        topic = TOPICS_BY_ID.get(topic_id) or HELP_TOPICS[0]
        self.current_topic_id = topic.topic_id
        self.browser.setHtml(render_topic_html(topic))
        item = self._items_by_id.get(topic.topic_id)
        if item is not None:
            self.toc.blockSignals(True)
            self.toc.setCurrentItem(item)
            self.toc.scrollToItem(item)
            self.toc.blockSignals(False)
        if record_history:
            if self._hist_pos + 1 < len(self._history):
                self._history = self._history[:self._hist_pos + 1]
            if not self._history or self._history[-1] != topic.topic_id:
                self._history.append(topic.topic_id)
                self._hist_pos = len(self._history) - 1
        self._sync_nav()

    def _sync_nav(self) -> None:
        self.back_btn.setEnabled(self._hist_pos > 0)
        self.fwd_btn.setEnabled(0 <= self._hist_pos < len(self._history) - 1)

    def _go_back(self) -> None:
        if self._hist_pos > 0:
            self._hist_pos -= 1
            self.show_topic(self._history[self._hist_pos], record_history=False)

    def _go_forward(self) -> None:
        if self._hist_pos + 1 < len(self._history):
            self._hist_pos += 1
            self.show_topic(self._history[self._hist_pos], record_history=False)


# --------------------------------------------------------------------------- #
# Global F1 context-aware help event filter
# --------------------------------------------------------------------------- #
class F1HelpFilter(QObject):
    """Application-level event filter that opens context-aware Help on F1."""

    def __init__(self, main_window: QWidget) -> None:
        super().__init__(main_window)
        self._main_window = main_window
        self._open_help: Optional[HelpDialog] = None

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (event.type() == QEvent.KeyPress
                and getattr(event, "key", lambda: None)() == Qt.Key_F1
                and getattr(event, "modifiers", lambda: Qt.NoModifier)() == Qt.NoModifier):
            active = (QApplication.activeModalWidget()
                      or QApplication.activeWindow()
                      or (watched if isinstance(watched, QWidget) else self._main_window))
            if isinstance(active, HelpDialog):
                return True
            self.open_context_help(active)
            return True
        return False

    def open_context_help(self, active: Optional[QWidget] = None,
                          topic_override: Optional[str] = None,
                          modal: bool = False) -> HelpDialog:
        target = active or QApplication.activeModalWidget() or QApplication.activeWindow() or self._main_window
        if topic_override and topic_override in TOPICS_BY_ID:
            tid, ctx = topic_override, TOPICS_BY_ID[topic_override].title
        else:
            tid, ctx = resolve_help_topic(target, self._main_window)
        parent = target if isinstance(target, QWidget) else self._main_window
        dlg = HelpDialog(topic_id=tid, context_label=ctx, parent=parent)
        self._open_help = dlg
        if modal:
            dlg.exec()
        else:
            dlg.setModal(isinstance(parent, QDialog) and parent.isModal())
            dlg.show()
            dlg.raise_()
            dlg.activateWindow()
        return dlg
