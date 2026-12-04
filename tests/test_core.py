# Drehzyklen - lathe cycle programming for LinuxCNC (gmoccapy)
# Copyright (C) 2026  nieson@web.de
#
# This program is free software; you can redistribute it and/or modify it under the terms of
# the GNU General Public License as published by the Free Software Foundation; either version 2
# of the License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY;
# without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
# See the GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License along with this program;
# if not, see <https://www.gnu.org/licenses/>.
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Tests of the cycle core (without GTK):  python3 tests/test_core.py   (or pytest)"""
import math
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from drehzyklen.cycles import (SPEED_FEED_MODES, Contour, Drill, EdgeBreak, Facing,  # noqa: E402
                               GCodeOp, LongTurning, Program, Stock, Taper, Thread)
from drehzyklen.geometry import (ContourError, parse_rows, polyline, resolve_rows,  # noqa: E402
                                 rows_to_text)
from drehzyklen.machine import Machine  # noqa: E402
from drehzyklen.material import simulate  # noqa: E402
from drehzyklen.settings import Settings  # noqa: E402
from drehzyklen.tools import (Tool, ToolTable, parse_tool_line, preset_tools,  # noqa: E402
                             tool_from_table)


def elements_of(text, default_corner=None, default_size=0):
    return resolve_rows(parse_rows(text), default_corner, default_size)


def lies_on_circle(element):
    start_ok = math.isclose(math.hypot(element.z0 - element.cz, element.r0 - element.cr),
                            element.radius, abs_tol=1e-7)
    end_ok = math.isclose(math.hypot(element.z1 - element.cz, element.r1 - element.cr),
                          element.radius, abs_tol=1e-7)
    return start_ok and end_ok


def tangent(first, second):
    tangent_in = first.tangent_end()
    tangent_out = second.tangent_start()
    cross = tangent_in[0] * tangent_out[1] - tangent_in[1] * tangent_out[0]
    dot = tangent_in[0] * tangent_out[0] + tangent_in[1] * tangent_out[1]
    return abs(cross) < 1e-6 and dot > 0


def tool_table():
    folder = tempfile.mkdtemp()
    return ToolTable(Machine(), os.path.join(folder, "werkzeuge.json"))


# ------------------------------------------------------------------ contour

def test_parser_increment_comma_roundtrip():
    rows = parse_rows("X0 Z0\nU10 # face\nW-20,5 R2\n(comment) X20 Z-40; X30\nG3 X40 Z-45 R5 RND1")
    assert [(row.x, row.z) for row in rows] == [(0, 0), (10, 0), (10, -20.5), (20, -40), (30, -40),
                                                (40, -45)]
    assert rows[2].corner == "R" and rows[2].csize == 2
    assert rows[5].is_arc and rows[5].ar == 5 and rows[5].corner == "R"
    assert rows_to_text(parse_rows(rows_to_text(rows))) == rows_to_text(rows)


def test_individual_corners_user_example():
    elements = elements_of("X0 Z0\nX50 C2 A30\nZ-20\nX60 R5\nZ-50")
    chamfer = elements[1]
    assert math.isclose(2 * chamfer.r0, 46.0, abs_tol=1e-6)
    assert math.isclose(chamfer.z1, -2 * math.tan(math.radians(30)), abs_tol=1e-6)
    other = elements_of("X0 Z0\nX50 C2 B30\nZ-20\nX60 R5\nZ-50")
    assert math.isclose(other[1].z1, -2.0, abs_tol=1e-6)
    arc = [element for element in elements if element.kind == "arc"][0]
    assert arc.radius == 5 and lies_on_circle(arc) and arc.ccw
    assert tangent(arc, elements[4])


def test_arcs_radius_center_tangential():
    short = elements_of("X10 Z-10\nG2 X20 Z-20 R10")[0]
    long = elements_of("X10 Z-10\nG2 X20 Z-20 R10 LA")[0]
    assert abs(math.degrees(short.sweep())) < 180 < abs(math.degrees(long.sweep()))
    centered = elements_of("X0 Z0\nG3 X30 Z-15 I0 K-15")[0]
    assert math.isclose(centered.radius, 15) and centered.ccw
    elements = elements_of("X0 Z0\nX20\nZ-10\nG3 X30 Z-15 TS\nZ-30")
    assert tangent(elements[1], elements[2])
    ball = elements_of("X0 Z0\nG3 X20 Z-26.1803 R15\nZ-40\nX32")
    assert math.isclose(ball[0].cz, -15, abs_tol=1e-3)
    try:
        elements_of("X10 Z-10\nG2 X20 Z-20 R3")
    except ContourError as error:
        assert "too small" in str(error)
    else:
        raise AssertionError


def test_fillet_between_line_and_arc():
    elements = elements_of("X0 Z0\nX20 R3\nG2 X30 Z-15 R12 RND2\nZ-30\nX40")
    assert len([element for element in elements if element.kind == "arc"]) == 3
    for index in range(len(elements) - 1):
        if elements[index].kind == "arc" or elements[index + 1].kind == "arc":
            assert tangent(elements[index], elements[index + 1]), index


# ------------------------------------------------------------------ program

def tube_stock():
    return Stock({"D": 64, "d": 16, "L": 120})


def all_ops():
    """Every cycle once, matching a tube Ø64/Ø16 (each generated on its own)."""
    return [Facing({"d_start": 64}),
            LongTurning({"d_start": 64, "d_end": 50, "start_kind": "chamfer", "start_size": 1,
                         "end_kind": "radius", "end_size": 2}),
            Taper({"mode": "angle", "d_start": 50, "d_end": 64, "angle": 15}),
            Thread({"diameter": 64, "pitch": 2}),
            EdgeBreak({"kind": "radius", "diameter": 64}),
            Contour({"comp": "G42"}),
            Drill({"diameter": 10}),
            Facing({"side": "inside", "d_start": 16, "d_end": 30, "z_start": 1, "z_end": -2}),
            LongTurning({"side": "inside", "d_start": 16, "d_end": 20, "z_end": -8,
                         "start_kind": "chamfer", "start_size": 1}),
            Taper({"side": "inside", "d_start": 24, "d_end": 18, "z_end": -6}),
            Thread({"side": "inside", "diameter": 20, "pitch": 1.5, "z_end": -5}),
            EdgeBreak({"side": "inside", "diameter": 16, "size": 1, "angle": 30}),
            Contour({"side": "inside", "contour": "X40 Z0 C1\nX30 Z-5 R1\nZ-8\nX16"})]


def test_program_generates_all_cycles_inside_and_outside():
    machine = Machine(tc_enabled=True, tc_x=100, tc_z=250)
    collected = []
    for op in all_ops():
        result = Program(machine, [op], stock=tube_stock()).generate()
        assert not result.errors, (op.KEY, op.side_text, result.errors)
        collected.append(result.gcode)
    gcode = "\n".join(collected)
    assert "G76 P2" in gcode and "G42" in gcode and "G40" in gcode and "G53 G0 X100" in gcode
    for text in collected:
        mode = "G7"
        for line in text.splitlines():
            if line in ("G7", "G8"):
                mode = line
            if line.startswith(("G2 ", "G3 ", "G76", "G53")):
                assert mode == "G8", line


def test_same_tool_no_tool_change_and_m6():
    machine = Machine(tc_enabled=True, tc_x=100, tc_z=250)
    ops = [Facing({"tool": 1}), LongTurning({"tool": 1}), Thread({"tool": 3}), Contour({"tool": 3})]
    gcode = Program(machine, ops, stock=Stock({"L": 100})).generate().gcode
    assert gcode.count(" M6 G43") == 2
    assert gcode.count("G53 G0 Z250") == 3
    assert "no tool change" in gcode and "Tool change position G53" in gcode


def test_machine_from_ini():
    folder = tempfile.mkdtemp()
    ini = os.path.join(folder, "t.ini")
    with open(ini, "w") as file:
        file.write("[SPINDLE_0]\nMAX_FORWARD_VELOCITY = 1800\n[AXIS_X]\nMAX_VELOCITY = 20\n"
                   "[AXIS_Z]\nMAX_VELOCITY = 40\n[DISPLAY]\nBACK_TOOL_LATHE = 1\n"
                   "[EMCIO]\nTOOL_TABLE = tool.tbl\nTOOL_CHANGE_POSITION = 1 2 3\n"
                   "[CHANGE_POSITION]\nX = 60\nY = 0\nZ = 180\n")
    machine = Machine.load(None, ini)
    assert machine.max_rpm == 1800 and machine.max_vel_x == 1200 and machine.max_vel_z == 2400
    assert machine.tc_enabled and (machine.tc_x, machine.tc_z) == (60, 180)
    assert machine.tool_table == os.path.join(folder, "tool.tbl")
    assert machine.default_spindle_dir == "M4"


def test_speed_feed_limits_and_spindle_direction():
    machine = Machine(max_rpm=4000, max_vel_x=600, max_vel_z=600)
    gcode = Program(machine, [LongTurning({"f_rough": 0.3, "f_finish": 0.1})]).generate().gcode
    assert "G96 D2000 " in gcode and " M3" in gcode
    machine = Machine(max_vel_z=1200, thread_speed_factor=0.8)
    assert "G97 S480 " in Program(machine, [Thread({"pitch": 2, "speed": 1000})]).generate().gcode
    machine = Machine(max_vel_x=500, max_vel_z=800, back_tool=True)
    op = LongTurning({"speed_feed": SPEED_FEED_MODES[3], "speed": 800, "f_rough": 900,
                      "f_finish": 100})
    result = Program(machine, [op]).generate()
    assert "G94" in result.gcode and "F500" in result.gcode and " M4" in result.gcode
    assert any("limited to 500 mm/min" in warning for warning in result.warnings)


def test_speed_feed_switch_converts_values():
    values = {"speed_feed": SPEED_FEED_MODES[1], "speed": 180.0, "d_start": 50.0,
              "f_rough": 0.25, "f_finish": 0.1}
    updates = LongTurning.switch("speed_feed", values, SPEED_FEED_MODES[0])
    assert updates["speed"] == round(180 * 1000 / (math.pi * 50))
    values = {"speed_feed": SPEED_FEED_MODES[3], "speed": 1000.0, "d_start": 50.0,
              "f_rough": 0.2, "f_finish": 0.1}
    updates = LongTurning.switch("speed_feed", values, SPEED_FEED_MODES[1])
    assert updates["f_rough"] == 200 and updates["f_finish"] == 100


def test_cycles_left_to_right():
    stock = Stock({"D": 50, "L": 60, "zero": "chuck"})
    groove = LongTurning({"d_start": 50, "d_end": 30, "z_start": 50, "z_end": 5})
    facing = Facing({"d_start": 30, "d_end": 50, "z_start": 10, "z_end": 14, "ap": 1})
    assert facing.z_sign() == -1
    material = simulate(stock, [groove], None, extra=facing)
    result = Program(Machine(), [facing], stock=stock).generate(start_material=material)
    assert not result.errors, result.errors
    feeds = [segment for segment in result.path if segment.kind == "feed"]
    assert max(segment.z1 for segment in feeds) > 13.9


def test_falling_taper_enters_obliquely():
    stock = Stock({"D": 44, "L": 90, "face": 0})
    taper = Taper({"d_start": 44, "d_end": 30, "z_start": 0, "z_end": -25, "ap": 1.5})
    result = Program(Machine(), [taper], stock=stock).generate()
    assert not result.errors, result.errors
    oblique = [segment for segment in result.path if segment.kind == "feed"
               and abs(segment.z1 - segment.z0) > 1e-3 and abs(segment.x1 - segment.x0) > 1e-3]
    assert len(oblique) >= 4
    # no feed move goes vertically below the cone surface
    for segment in result.path:
        if segment.kind == "feed" and abs(segment.z1 - segment.z0) < 1e-6:
            cone_radius = 22 - (0 - segment.z0) * 7 / 25
            assert min(segment.x0, segment.x1) / 2 >= cone_radius - 0.05 or segment.z0 < -24.9


def test_back_edge_chamfer_with_negative_angle():
    stock = Stock({"D": 50, "L": 90, "face": 0})
    neck = LongTurning({"d_start": 50, "d_end": 30, "z_start": -20, "z_end": -40})
    edge = EdgeBreak({"diameter": 50, "angle": -30, "size": 3, "z_start": -20, "ap": 0.7})
    assert edge.is_back_edge()
    material = simulate(stock, [neck], None, extra=edge)
    result = Program(Machine(), [edge], stock=stock).generate(start_material=material)
    assert not result.errors, result.errors
    outline = edge.outline()
    assert outline[-1].z1 == -20 and outline[-1].r1 < 25


def _surface(points, z):
    best = None
    for (z_start, r_start), (z_end, r_end) in zip(points, points[1:]):
        if min(z_start, z_end) - 1e-9 <= z <= max(z_start, z_end) + 1e-9:
            if abs(z_end - z_start) < 1e-12:
                radius = r_start
            else:
                radius = r_start + (z - z_start) / (z_end - z_start) * (r_end - r_start)
            if best is None or radius > best:
                best = radius
    return best


def _check_no_gouge(op, stock, inside):
    result = Program(Machine(), [op], stock=stock).generate()
    assert not result.errors, result.errors
    if inside:
        sign = -1
    else:
        sign = 1
    points = [(z, sign * r) for z, r in polyline(op.real_elements(), 1.0)]
    for segment in result.path:
        if segment.kind == "arc":
            continue
        for step in range(11):
            z = segment.z0 + (segment.z1 - segment.z0) * step / 10
            radius = sign * (segment.x0 + (segment.x1 - segment.x0) * step / 10) / 2
            surface = _surface(points, z)
            if surface is not None:
                assert radius >= surface - 1e-3, (segment, z, radius, surface)


def test_roughing_stays_outside_part():
    _check_no_gouge(Contour({"corner_mode": "none", "ap": 1,
                             "contour": "X20 Z0\nZ-10\nX30 Z-15 R2\nX24 Z-20\nZ-25 R1\nX36 Z-30\n"
                                        "Z-40\nX40"}), Stock({"D": 40, "L": 90, "face": 0}), False)


def test_inside_roughing_stays_in_bore():
    _check_no_gouge(Contour({"side": "inside", "ap": 1,
                             "contour": "X50 Z0 C2\nX40 Z-15 R3\nX30 Z-20 R2\nZ-35\nG2 X24 Z-38 R3\n"
                                        "X18"}), Stock({"D": 70, "d": 18, "L": 90, "face": 0}), True)


def test_rapid_collision_detected():
    stock = Stock({"D": 50, "L": 90, "face": 0})
    op = LongTurning({"d_start": 50, "d_end": 40, "z_start": -40, "z_end": -10})
    result = Program(Machine(), [op], stock=stock).generate()
    assert any("rapid move through material" in error for error in result.errors)


def test_stock_and_chuck_check():
    stock = Stock({"D": 50, "L": 40, "zero": "front", "face": 1})
    assert stock.z_front == 1 and stock.z_chuck == -39
    result = Program(Machine(), [LongTurning({"z_end": -45})], stock=stock).generate()
    assert any("collision" in error for error in result.errors)
    result = Program(Machine(), [Drill({"z_end": -60})], stock=stock).generate()
    assert not result.errors and any("chuck face" in warning for warning in result.warnings)


def test_gcode_step_between_cycles():
    ops = [Facing({"tool": 1}), GCodeOp({"code": "M5\nM0 (Späne)"}), LongTurning({"tool": 1})]
    gcode = Program(Machine(), ops, stock=Stock({"L": 100})).generate().gcode
    after = gcode[gcode.index("M0 (Späne)"):]
    assert "M6" not in after and "G96" in after and "M8" in after


def test_material_simulation():
    stock = Stock({"D": 50, "d": 0, "L": 60})
    ops = [Facing({"d_start": 50, "z_start": 1, "z_end": 0}),
           LongTurning({"d_start": 50, "d_end": 40, "z_end": -20}), Drill({"z_end": -10})]
    material = simulate(stock, ops)

    def nearest(z):
        return min(range(material.count), key=lambda index: abs(material.z[index] - z))

    assert math.isclose(material.outer[nearest(-10)], 20, abs_tol=0.05)
    assert material.outer[nearest(0.5)] <= material.inner[nearest(0.5)] + 1e-6
    assert material.inner[nearest(-5)] > 4.9


# ------------------------------------------------------------------ tools

def test_tool_checks():
    table = tool_table()
    # T1 C right outside, T2 C left, T7 V right, T10 thread, T11 drill
    thread = Thread({"tool": 1})
    result = Program(Machine(), [thread], tools=table).generate()
    assert any("cannot cut a thread" in error for error in result.errors)
    thread.set("tool_ok", True)
    result = Program(Machine(), [thread], tools=table).generate()
    assert not result.errors and any("released" in warning for warning in result.warnings)
    left_tool = Program(Machine(), [LongTurning({"tool": 2})], tools=table).generate()
    assert any("wrong cutting direction" in error for error in left_tool.errors)
    falling = Taper({"d_start": 44, "d_end": 30, "z_start": 0, "z_end": -10, "tool": 1})
    result = Program(Machine(), [falling], stock=Stock({"D": 44}), tools=table).generate()
    assert any("clearance angle" in error for error in result.errors)
    falling.set("tool", 7)
    result = Program(Machine(), [falling], stock=Stock({"D": 44}), tools=table).generate()
    assert not result.errors, result.errors
    inside = LongTurning({"side": "inside", "d_start": 16, "d_end": 20, "z_end": -10, "tool": 1})
    result = Program(Machine(), [inside], stock=Stock({"d": 16}), tools=table).generate()
    assert any("inside tool" in error for error in result.errors)


def test_tool_table_from_linuxcnc():
    entry = parse_tool_line("T3 P3 X+0.0 Z+0.0 D+0.8 I+0.0 J+0.0 Q0 ; unbekannt")
    tool = tool_from_table(entry, back_tool=False)
    assert tool.needs_input
    folder = tempfile.mkdtemp()
    table_path = os.path.join(folder, "tool.tbl")
    with open(table_path, "w") as file:
        file.write("T1 P1 D0.8 I95 J155 Q2 ;a\nT3 P3 D0.4 I0 J0 Q0 ;b\n")
    machine = Machine(tool_table=table_path)
    table = ToolTable(machine, os.path.join(folder, "werkzeuge.json"))
    assert table.from_linuxcnc and not table.get(1).needs_input
    assert [tool.number for tool in table.pending()] == [3]
    table.assign(table.get(3), "D", "right", "outside", 93.0, 0.4, 0.0, 0.0, "")
    reloaded = ToolTable(machine, os.path.join(folder, "werkzeuge.json"))
    assert not reloaded.get(3).needs_input and reloaded.get(3).kind == "D"
    with open(table_path, "w") as file:
        file.write("T1 P1 D0.8 I95 J155 Q2 ;a\nT3 P3 D0.8 I0 J0 Q0 ;b geändert\n")
    changed = ToolTable(machine, os.path.join(folder, "werkzeuge.json"))
    assert changed.get(3).needs_input            # tool changed -> ask again


def test_presets_and_settings():
    kinds = [(tool.kind, tool.hand) for tool in preset_tools()]
    for kind in ("C", "D", "T", "V"):
        assert (kind, "right") in kinds and (kind, "left") in kinds
    assert ("groove", "neutral") in kinds and ("thread", "neutral") in kinds
    folder = tempfile.mkdtemp()
    settings = Settings(os.path.join(folder, "settings.json"))
    names = [snippet["name"] for snippet in settings.snippets]
    assert "Remove chips" in names and "Measure" in names
    settings.add_snippet("Test", "M0")
    settings.remember_dir(os.path.join(folder, "teil.ngc"))
    again = Settings(os.path.join(folder, "settings.json"))
    assert again.last_dir == folder and any(snippet["name"] == "Test" for snippet in again.snippets)


def test_old_project_keys():
    old = LongTurning({"stock_d": 45, "target_d": 30, "chamfer": 1, "end_radius": 2,
                       "speed_mode": "G97"})
    assert old.d_start == 45 and old.d_end == 30 and old.start_kind == "chamfer"
    assert old.spindle_mode() == "G97"
    assert EdgeBreak({"edge_d": 33}).diameter == 33
    assert Drill({"drill_d": 8}).diameter == 8


def test_facing_no_false_rapid_collision():
    """A rapid right on the face that was just cut is no error (grid resolution)."""
    cases = [(Facing({"d_start": 51, "d_end": -0.4, "z_start": 1, "z_end": 0}), {"D": 50}),
             (Facing({"side": "inside", "d_start": 8, "d_end": 15, "z_start": 1, "z_end": -15}),
              {"D": 50, "d": 10})]
    for op, stock_values in cases:
        for length in range(20, 200, 7):
            stock = Stock(dict(stock_values, L=length))
            before = simulate(stock, [], 0, extra=op)
            result = Program(Machine(), [op], stock=stock).generate(start_material=before)
            assert not result.errors, (length, result.errors)


def test_inside_facing_outward_order():
    """Inside outwards: to depth in the bore, cut outwards, lift, back."""
    op = Facing({"side": "inside", "d_start": 8, "d_end": 15, "z_start": 1, "z_end": -15})
    gcode = Program(Machine(), [op], stock=Stock({"D": 50, "d": 10})).generate().gcode
    finish = gcode[gcode.index("(Finishing)"):].splitlines()
    assert finish[1:5] == ["G0 Z-15", "G1 X15 F0.08", "G0 Z-14", "G0 X6"], finish


def test_thread_exit_taper_in_preview():
    op = Thread({"diameter": 20, "pitch": 2, "z_end": -25, "chamfer_l": 2, "chamfer_e": 5})
    result = Program(Machine(), [op], stock=Stock({"D": 20})).generate()
    threads = [segment for segment in result.path if segment.kind == "thread"]
    tapered = [segment for segment in threads
               if abs(segment.x1 - segment.x0) > 1e-6 and abs(segment.z1 - segment.z0) > 1e-6]
    assert tapered and all(math.isclose(segment.z0, -20) and math.isclose(segment.z1, -25)
                           and math.isclose(segment.x1, 20) for segment in tapered)
    assert "E5 L2" in result.gcode


def test_gcode_block_restarts_spindle_and_coolant():
    ops = [Facing({"d_start": 51}), GCodeOp({"code": "M5 M9 M0"}),
           Facing({"d_start": 51, "z_start": 0, "z_end": -1})]
    gcode = Program(Machine(), ops, stock=Stock({"D": 50})).generate().gcode
    after_block = gcode.split("(--- end of own G-code ---)")[1].splitlines()
    assert after_block[2].endswith(" M3") and after_block[3] == "M8", after_block[:5]


def test_cutting_data_is_remembered():
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "settings.json")
    settings = Settings(path)
    keys = LongTurning.cutting_keys()
    assert "f_rough" in keys and "tool" in keys
    assert "d_start" not in keys and "tool_ok" not in keys
    settings.remember_cutting("long/inside", {"tool": 12, "f_rough": 0.15})
    assert Settings(path).cutting["long/inside"] == {"tool": 12, "f_rough": 0.15}
    # settings of version 0.4 (German keys and values) are migrated
    with open(path, "w", encoding="utf-8") as file:
        file.write('{"cutting": {"long/Innen": {"tool": 12, "comp": "aus"}}}')
    assert Settings(path).cutting["long/inside"] == {"tool": 12, "comp": "off"}


def test_ini_from_machine_tab_and_insert_kind():
    """Without LinuxCNC: INI from machine.json (machine tab), tool.tbl relative to the INI."""
    folder = tempfile.mkdtemp()
    with open(os.path.join(folder, "lathe.ini"), "w", encoding="utf-8") as file:
        file.write("[EMCIO]\n# tool table file\nTOOL_TABLE = lathe.tbl\n")
    with open(os.path.join(folder, "lathe.tbl"), "w", encoding="utf-8") as file:
        file.write("T1 P1 X-12.0 Z-25.0 D0.4 I26.0 J86.0 Q2.0 ;60 Grad vorn\n")
    machine_json = os.path.join(folder, "machine.json")
    Machine(ini_file=os.path.join(folder, "lathe.ini")).save(machine_json)
    saved_environment = os.environ.pop("INI_FILE_NAME", None)
    try:
        machine = Machine.load(machine_json)
    finally:
        if saved_environment is not None:
            os.environ["INI_FILE_NAME"] = saved_environment
    assert machine.tool_table == os.path.join(folder, "lathe.tbl")
    table = ToolTable(machine, os.path.join(folder, "werkzeuge.json"))
    assert table.from_linuxcnc and table.get(1).kind == "T"     # 60° is T, not D (55°)
    assert LongTurning().comp == "auto"


def test_tool_table_change_is_detected():
    folder = tempfile.mkdtemp()
    table_path = os.path.join(folder, "lathe.tbl")
    with open(table_path, "w", encoding="utf-8") as file:
        file.write("T1 P1 D0.4 I26.0 J86.0 Q2.0 ;60 Grad vorn\n")
    table = ToolTable(Machine(tool_table=table_path), os.path.join(folder, "werkzeuge.json"))
    assert not table.changed_on_disk() and sorted(table.tools) == [1]
    with open(table_path, "a", encoding="utf-8") as file:
        file.write("T2 P2 D0.1 I50.0 J85.0 Q2.0 ;35 Grad vorn\n")
    assert table.changed_on_disk()
    table.load()
    assert not table.changed_on_disk() and sorted(table.tools) == [1, 2]


def test_thread_tool_55_degrees_from_table():
    """A 55° tip (I117.5 J62.5) is a threading tool; changing the type keeps the angles."""
    folder = tempfile.mkdtemp()
    table_path = os.path.join(folder, "lathe.tbl")
    with open(table_path, "w", encoding="utf-8") as file:
        file.write("T7 P7 D0.1 I117.5 J62.5 Q6 ;Whitworth 55\n")
    data_path = os.path.join(folder, "werkzeuge.json")
    table = ToolTable(Machine(tool_table=table_path), data_path)
    tool = table.get(7)
    assert tool.kind == "thread" and math.isclose(tool.insert_angle, 55.0)
    assert tool.label().startswith("T7  Threading tool 55°")
    assert not Thread().tool_problems(tool)
    table.assign(tool, "D", "right", "outside", 93.0, 0.0, 0.0, 0.0, "")
    table.assign(tool, "thread", "right", "outside", 93.0, 0.0, 0.0, 0.0, "", 60.0)
    reloaded = ToolTable(Machine(tool_table=table_path), data_path).get(7)
    assert reloaded.kind == "thread" and reloaded.sector() == (62.5, 117.5)
    assert math.isclose(reloaded.insert_angle, 55.0)          # not switched to 60°
    preset = Tool(9, kind="thread", hand="neutral", tip_angle=55.0)
    assert preset.sector() == (62.5, 117.5)


def test_thread_from_table():
    values = {"side": "outside", "norm": "M", "size_m": "M12"}
    values.update(Thread.switch("norm", values))
    outside = Thread(values)
    assert outside.diameter == 12 and outside.pitch == 1.75
    assert math.isclose(outside.eff_depth(), 0.6134 * 1.75)
    assert "Pre-turn to Ø11.82" in outside.pre_turn_hint()
    values["side"] = "inside"
    values.update(Thread.switch("side", values))
    inside = Thread(values)
    assert math.isclose(inside.diameter, 10.106, abs_tol=1e-3)            # core Ø D1
    assert math.isclose(inside.diameter + 2 * inside.eff_depth(), 12.0, abs_tol=1e-3)
    values = {"side": "outside", "norm": "UNF", "size_unf": "1/4-28 UNF", "z_end": -10}
    values.update(Thread.switch("norm", values))
    unf = Thread(values)
    assert math.isclose(unf.diameter, 6.35) and "G76 P0.907143 " in Program(
        Machine(), [unf], stock=Stock({"D": 6.35})).generate().gcode
    values = {"side": "outside", "norm": "BSW", "size_bsw": "1/2-12 BSW"}
    values.update(Thread.switch("norm", values))
    whitworth = Thread(values)
    assert whitworth.infeed == 27.0 and math.isclose(whitworth.eff_depth(), 0.6403 * 25.4 / 12)
    tool_60 = Tool(1, kind="thread", hand="neutral")
    tool_55 = Tool(2, kind="thread", hand="neutral", tip_angle=55.0)
    assert whitworth.tool_problems(tool_60) and not whitworth.tool_problems(tool_55)
    assert unf.tool_problems(tool_55) and not unf.tool_problems(tool_60)


def test_round_two_fixes():
    """Inside facing with an outside tool, tool change X only, M5/M9 in a G-code block."""
    tools = {tool.number: tool for tool in preset_tools()}
    inside = Facing({"side": "inside", "d_start": -0.4, "d_end": 10, "z_start": 1, "z_end": 0})
    assert inside.tool_problems(tools[7])
    machine = Machine(tc_enabled=True, tc_x=200, tc_move_z=False)
    gcode = Program(machine, [Facing({"d_start": 51})], stock=Stock({"D": 50})).generate().gcode
    assert "G53 G0 X200" in gcode and "G53 G0 Z" not in gcode
    ops = [Facing({"d_start": 51}), GCodeOp({"code": "M5\nM9\nM0", "restart": False}),
           Facing({"d_start": 51, "z_start": 0, "z_end": -1})]
    gcode = Program(Machine(), ops, stock=Stock({"D": 50})).generate().gcode
    after = gcode.split("(--- end of own G-code ---)")[1]
    assert " M3" in after.split("G0")[0] and "M8" in after.split("G0")[0]


def test_orientation_angles_and_table_writing():
    from drehzyklen.tools import table_angles, write_table_line
    tool = tool_from_table(parse_tool_line("T9 X12 Z50 D0.8 I240 J300 Q7 ;Innengewinde"), False)
    assert tool.shank_direction() == 0.0                        # Q7: shank towards +Z
    assert table_angles(tool, False) == (240.0, 300.0, 7)
    boring_bar = preset_tools()[11]
    assert table_angles(boring_bar, False) == (273.0, 328.0, 3)  # written as positive angles
    # front angle I = main cutting edge: right-hand edge towards -Z, left-hand towards +Z
    assert table_angles(preset_tools()[0], False) == (85.0, 5.0, 2)      # ISO C right
    assert table_angles(preset_tools()[1], False) == (95.0, 175.0, 1)    # ISO C left
    assert table_angles(preset_tools()[9], False) == (120.0, 60.0, 6)    # threading 60°
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "tool.tbl")
    with open(path, "w", encoding="utf-8") as file:
        file.write("T1 P1 X-12 Z-25 D0.4 I26 J86 Q2 ;alt\n")
    write_table_line(path, Tool(1, 1, "C", "right", "outside", 0.8, 95.0, comment="new"), 5, 85, 2)
    write_table_line(path, boring_bar, 273, 328, 3)
    lines = open(path, encoding="utf-8").read().splitlines()
    assert lines[0] == "T1 P1 X-12 Z-25 D1.6 I5 J85 Q2 ;new"
    assert lines[1].startswith("T12 P12 X0 Z0 D0.8 I273 J328 Q3")


def test_user_thread_file():
    from drehzyklen import threads
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "threads.json")
    try:
        threads.load(path)                                       # creates the example file
        assert os.path.isfile(path) and threads.find("Own", "M12x0.75 (example)")
        with open(path, "w", encoding="utf-8") as file:
            file.write('{"threads": [{"norm": "UNF", "name": "Sonder 7/16-28", '
                       '"diameter_inch": 0.4375, "tpi": 28}]}')
        threads.load(path)
        spec = threads.find("UNF", "Sonder 7/16-28")
        assert spec is not None and math.isclose(spec.pitch, 25.4 / 28)
        assert any(param.key == "size_unf" and "Sonder 7/16-28" in param.choices
                   for param in Thread.all_params())
    finally:
        threads.load()



def test_opposite_radii_blend_tangentially():
    """R2 inside and R5 outside on a 5 mm step: the radii run into each other."""
    from drehzyklen.geometry import parse_rows, resolve_rows
    text = "X0 Z0\nX50 Z0\nX50 Z-20 R2\nX60 Z-20 R5\nX60 Z-50"
    elements = resolve_rows(parse_rows(text))
    arcs = [element for element in elements if element.kind == "arc"]
    assert [arc.radius for arc in arcs] == [2, 5]
    for first, second in zip(elements, elements[1:]):
        assert math.dist(first.end, second.start) < 1e-9
        if first.kind != "arc" and second.kind != "arc":
            continue                    # sharp corner at P2
        tangent_out, tangent_in = first.tangent_end(), second.tangent_start()
        assert tangent_out[0] * tangent_in[0] + tangent_out[1] * tangent_in[1] > 0.9999
    # two radii in the same direction that do not fit are still an error
    try:
        resolve_rows(parse_rows("X0 Z0\nX50 Z0\nX50 Z-5\nX60 Z-5 R4\nX60 Z-8 R4\nX50 Z-8"))
    except ValueError:
        pass
    else:
        raise AssertionError("expected an error")


def test_special_tool_from_front_and_back_angle():
    from drehzyklen.tools import NEUTRAL, OUTSIDE, Tool, set_special_angles, table_angles
    tool = Tool(20, kind="special")
    set_special_angles(tool, 120, 70, 80, back_tool=False)
    assert tool.table_sector == (70, 120) and tool.insert_angle == 50
    assert tool.hand == NEUTRAL and tool.position == OUTSIDE
    assert tool.shank_direction() == 80
    set_special_angles(tool, 120, 70, None, back_tool=False)
    assert tool.shank_direction() == 95
    assert table_angles(tool, back_tool=False)[:2] == (120, 70)          # as entered



def test_glade_file_matches_the_code():
    """Every object the code needs is in the Glade file, every signal handler exists."""
    import ast
    from xml.etree import ElementTree
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    gui_source = open(os.path.join(root, "drehzyklen", "gui.py"), encoding="utf-8").read()
    tree = ast.parse(gui_source)
    required = None
    names = set()
    for node in ast.walk(tree):
        target_name = ""
        if isinstance(node, ast.Assign):
            target_name = getattr(node.targets[0], "id", "")
        if target_name == "REQUIRED_OBJECTS":
            required = ast.literal_eval(node.value)
        if isinstance(node, ast.FunctionDef) and node.name == "handlers":
            for inner in ast.walk(node):
                if isinstance(inner, ast.Dict):
                    names.update(key.value for key in inner.keys)
    ui = ElementTree.parse(os.path.join(root, "drehzyklen", "ui", "drehzyklen.ui"))
    ids = {element.get("id") for element in ui.iter("object")}
    assert required and not set(required) - ids, set(required) - ids
    used = {signal.get("handler") for signal in ui.iter("signal")}
    assert not used - names, used - names



def test_lead_angle_limit_and_free_holder_axis():
    """κ + ε must not exceed 180° (minor edge would rub); the holder angle is independent."""
    from drehzyklen.tools import lead_angle_problem, table_angles
    assert lead_angle_problem("C", 95.0) == ""
    assert lead_angle_problem("C", 100.0) == ""                 # minor edge exactly 0°
    assert "100" in lead_angle_problem("C", 105.0)              # -5°: maximum 100° for ISO C
    assert lead_angle_problem("V", 140.0) == ""
    assert lead_angle_problem("thread", 170.0) == ""            # κ not used there
    machine = Machine()
    table = ToolTable(machine, os.path.join(tempfile.mkdtemp(), "tools.json"))
    tool = table.get(1)                                         # ISO C right, κ 95°
    table.assign(tool, "C", "right", "outside", 95.0, 0.8, 0, 0, "", 0.0, None, 90.0)
    assert tool.sector() == (5.0, 85.0)                         # insert unchanged by the holder
    assert tool.shank_direction() == 90.0 and tool.entered_axis
    assert table_angles(tool, False) == (85.0, 5.0, 6)          # Q from the holder direction
    reloaded = ToolTable(machine, table.data_path).get(1)
    assert reloaded.shank_direction() == 90.0
    table.assign(tool, "C", "right", "outside", 95.0, 0.8, 0, 0, "", 0.0, None, None)
    assert tool.shank_direction() == 45.0                       # empty = bisector



def test_variables_make_part_variants():
    """Fields with $variables: changing a variable changes the part (a variant)."""
    from drehzyklen.variables import VariableError, parse_definitions
    definitions = parse_definitions("Diameter = $StockDiameter - 4  ; finished Ø\n"
                                    "Length = 30\nHalf = $Length / 2")
    stock = Stock({"D": 50})
    long_turning = LongTurning({"tool": 1, "d_start": "$StockDiameter", "d_end": "$Diameter",
                                "z_start": 0, "z_end": "-$Length"})
    contour = Contour({"tool": 7, "contour": "X0 Z0\nX[$Diameter - 10] Z0\n"
                                           "X[$Diameter - 10] Z[-$Half]\nX$Diameter Z[-$Half]"})
    program = Program(Machine(), [long_turning, contour], stock=stock, tools=tool_table(),
                      variables=definitions)
    result = program.generate()
    assert not result.errors, result.errors
    assert long_turning.d_end == 46 and long_turning.z_end == -30
    assert "X36 Z-15" in contour.contour
    # variant: thicker stock, longer part
    program.stock = Stock({"D": 60}, definitions)
    program.variables = parse_definitions("Diameter = $StockDiameter - 4\nLength = 40\n"
                                          "Half = $Length / 2")
    program.generate()
    assert long_turning.d_end == 56 and long_turning.z_end == -40
    # saved as entered, read back the same
    loaded = Program.from_json(program.to_json(), Machine(), tool_table())
    assert loaded.ops[0].raw["d_end"] == "$Diameter" and loaded.ops[0].d_end == 56
    # errors: unknown variable, loop
    broken = LongTurning({"tool": 1, "d_end": "$Missing"})
    errors = Program(Machine(), [broken], tools=tool_table()).generate().errors
    assert any("$Missing" in error for error in errors)
    try:
        parse_definitions("A = $B\nB = $A")
        looping = Program(Machine(), [], variables=parse_definitions("A = $B\nB = $A"))
        looping.variable_set().value("A")
    except VariableError as error:
        assert "refer to each other" in str(error)
    else:
        raise AssertionError("loop not found")



def test_npt_taper_thread_with_g33():
    """NPT 1/2: taper 1:16, D at the small end, every pass a G33 move along the taper."""
    from drehzyklen import threads
    spec = threads.find("NPT", "1/2 NPT")
    assert spec.taper == 16 and abs(spec.pitch - 25.4 / 14) < 1e-9
    values = {"tool": 10, "norm": "NPT", "size_npt": "1/2 NPT", "z_begin": 0, "z_end": -30,
              "z_start": 5}
    values.update(Thread.switch("size_npt", values))
    assert values["taper"] == 16 and abs(values["z_end"] + spec.length) < 1e-3
    thread = Thread(values)
    result = Program(Machine(), [thread], stock=Stock({"D": 22}), tools=tool_table()).generate()
    assert not result.errors, result.errors
    moves = [line for line in result.gcode.splitlines() if line.startswith("G33")]
    assert moves and not any(line.startswith("G76") for line in result.gcode.splitlines())
    assert len(moves) == len(thread.passes()) + thread.spring
    # last pass: crest Ø at Z2 minus twice the depth (0.8·P)
    final = float(moves[-1].split()[1][1:])
    expected = thread.diameter + spec.length / 16 - 2 * 0.8 * spec.pitch
    assert abs(final - expected) < 1e-3


def test_variable_change_out_of_limits_is_an_error():
    """A calculated value outside the limits of its field (here Ø end < 0 after the stock was
    made thinner) is an error of that step, shown in red in the program list."""
    long_turning = LongTurning({"tool": 1, "d_start": "$StockDiameter",
                                "d_end": "$StockDiameter - 20", "z_start": 0, "z_end": -20})
    program = Program(Machine(), [long_turning], stock=Stock({"D": 50}), tools=tool_table())
    assert not any("d:" in error for error in program.generate().errors)
    program.stock = Stock({"D": 15})
    errors = program.generate().errors
    assert any("d:" in error and "(-5)" in error for error in errors), errors
    assert 1 in program.errors_by_row(errors)


def test_end_point_is_the_start_of_the_next_cycle():
    """End points (Ø, Z) a following cycle starts at; the start fields they go into."""
    assert LongTurning({"d_end": 50, "z_end": -30}).end_point() == (50, -30)
    assert Taper({"d_end": 44, "z_end": -55}).end_point() == (44, -55)
    assert EdgeBreak({"diameter": 40, "z_start": 0}).end_point() == (40, 0)
    assert Contour({"contour": "X0 Z0\nX40 Z0\nX40 Z-20"}).end_point() == (40, -20)
    assert Facing({}).end_point() is None            # ends in the centre - no start point
    assert LongTurning.START_KEYS == ("d_end", "z_start")   # Ø start stays the material
    assert Taper.START_KEYS == ("d_start", "z_start")
    assert Facing.START_KEYS is None


def test_groove_bottom_has_the_corner_radius_of_the_tool():
    """The corner radius of the grooving tool rounds the groove bottom - also in the preview of
    the removed material (not a sharp rectangle)."""
    from types import SimpleNamespace
    from drehzyklen.cycles.groove import Groove
    tool = SimpleNamespace(kind="groove", width=3.0, reference="left", nose_radius=0.5)
    groove = Groove({"side": "outside", "d_start": 50, "d_end": 40, "z_start": -20,
                     "z_end": -26})
    assert groove.corner_radius() == 0                # without tool data: sharp
    groove.prepare(tool)
    assert groove.corner_radius() == 0.5
    assert [element.kind for element in groove.outline()].count("arc") == 2
    material = simulate(Stock({"D": 50}), [groove], None)
    index = min(range(material.count), key=lambda i: abs(material.z[i] - -20.05))
    middle = min(range(material.count), key=lambda i: abs(material.z[i] - -23))
    assert abs(material.outer[middle] - 20) < 1e-6    # groove bottom
    assert material.outer[index] > 20.2               # material left in the rounded corner


def test_tool_corner_radius_rounds_inner_corners():
    """A turning tool with corner radius r leaves the inner corners rounded with r (preview and
    material for the following cycles); outer corners stay sharp."""
    from types import SimpleNamespace
    turning = LongTurning({"d_start": 64, "d_end": 50, "z_start": 0, "z_end": -30})
    turning.prepare(SimpleNamespace(nose_radius=3.0, kind="C"))
    material = simulate(Stock({"D": 64, "L": 70}), [turning], None)

    def outer(z):
        return material.outer[min(range(material.count), key=lambda i: abs(material.z[i] - z))]
    assert abs(outer(-10) - 25) < 1e-6                       # turned Ø50
    assert abs(outer(-29) - (28 - math.sqrt(9 - 4))) < 0.05  # arc r3 in the shoulder corner
    assert abs(outer(-35) - 32) < 1e-6                       # shoulder untouched
    sharp = simulate(Stock({"D": 64, "L": 70}),
                     [LongTurning({"d_start": 64, "d_end": 50, "z_start": 0, "z_end": -30})],
                     None)
    index = min(range(sharp.count), key=lambda i: abs(sharp.z[i] - -29.5))
    assert abs(sharp.outer[index] - 25) < 1e-6               # without radius: sharp corner


def test_steps_as_one_contour_merge_and_finishing_step():
    """Long turning, taper and long turning (and a chamfer) as one contour: merged into a
    contour step or finished by a finishing step over all of them."""
    from drehzyklen.cycles import FinishContour
    from drehzyklen.cycles.merge import check_steps, contour_text, merged_values
    ops = [LongTurning({"tool": 1, "d_start": 64, "d_end": 40, "z_start": 0, "z_end": -30,
                        "end_kind": "radius", "end_size": 2}),
           Taper({"tool": 1, "d_start": 44, "d_end": 56, "z_start": -30, "z_end": -40}),
           LongTurning({"tool": 1, "d_start": 64, "d_end": 56, "z_start": -40, "z_end": -60}),
           EdgeBreak({"tool": 1, "diameter": 40, "z_start": 0, "kind": "chamfer", "size": 1})]
    assert not check_steps(ops, [1, 2, 3, 4])
    text = contour_text(ops, [1, 2, 3, 4])
    lines = text.splitlines()
    assert lines[1] == "X40 Z0 C1" and lines[-1] == "X64 Z-60"
    assert any(line.startswith("G2 X44 Z-30") for line in lines)     # radius as arc
    contour = Contour(merged_values(ops, [1, 2, 3, 4]))
    assert not Program(Machine(), [contour], stock=Stock({"D": 64, "L": 70})).generate().errors
    # finishing step: the steps stay, the contour follows changes of the steps
    finish = FinishContour({"tool": 1, "first": 1, "last": 4})
    program = Program(Machine(), ops + [finish], stock=Stock({"D": 64, "L": 70}))
    result = program.generate()
    assert not result.errors, result.errors
    assert "Z-60" in result.gcode.split("--- 5:")[1]
    ops[2].set("z_end", -55)
    program.generate()
    assert "Z-55" in finish.contour and "Z-60" not in finish.contour
    loaded = Program.from_json(program.to_json(), Machine())
    loaded.resolve_all()
    assert isinstance(loaded.ops[4], FinishContour) and not loaded.ops[4].source_error
    # problems: other tool, a step after the finishing step
    ops[1].set("tool", 3)
    assert any("T3" in problem for problem in check_steps(ops, [1, 2]))
    late = Program(Machine(), [FinishContour({"tool": 1, "first": 1, "last": 2})] + ops[:2])
    assert late.generate().errors


def test_roughing_only_leaves_the_finishing_allowance():
    """Without its own finishing pass a step leaves the finishing allowance (preview and
    material), the finishing step over the steps removes it."""
    from drehzyklen.cycles import FinishContour
    turning = LongTurning({"tool": 1, "d_start": 64, "d_end": 40, "z_start": 0, "z_end": -30,
                           "allow_x": 0.4, "do_finish": False})
    stock = Stock({"D": 64, "L": 70})

    def outer(material, z):
        return material.outer[min(range(material.count), key=lambda i: abs(material.z[i] - z))]
    assert abs(outer(simulate(stock, [turning], None), -10) - 20.2) < 1e-6
    finish = FinishContour({"tool": 1, "first": 1, "last": 1})
    program = Program(Machine(), [turning, finish], stock=stock)
    assert not program.generate().errors
    assert abs(outer(simulate(stock, program.ops, None), -10) - 20.0) < 1e-6


def test_facing_roughing_and_finishing_switches():
    """Facing has the switches »Roughing« and »Finishing« like the other turning cycles."""
    def face_levels(values):
        op = Facing(dict({"d_start": 50, "d_end": -0.4, "z_start": 1, "z_end": 0, "ap": 0.5,
                          "allow_z": 0.1}, **values))
        result = Program(Machine(), [op], stock=Stock({"D": 50})).generate()
        assert not result.errors, result.errors
        levels = [round(segment.z0, 3) for segment in result.path
                  if segment.kind == "feed" and abs(segment.z0 - segment.z1) < 1e-9
                  and abs(segment.x0 - segment.x1) > 1]
        return levels, "(Finishing)" in result.gcode, op
    levels, finishing, _op = face_levels({})
    assert levels == [0.5, 0.1, 0.0] and finishing, levels
    levels, finishing, op = face_levels({"do_finish": False})
    assert levels == [0.5, 0.1] and not finishing, levels
    assert op.material_cuts()[0][1] == 0.1          # the allowance stays
    levels, finishing, _op = face_levels({"do_rough": False})
    assert levels == [0.0] and finishing, levels
    levels, finishing, op = face_levels({"do_rough": False, "do_finish": False})
    assert levels == [] and op.material_cuts() == []
    assert op.check(Machine())                      # warning: the step does not cut


def test_facing_as_part_of_one_contour():
    """A facing step becomes the face of the contour, cut where the next piece starts."""
    from drehzyklen.cycles import FinishContour
    from drehzyklen.cycles.merge import contour_text, merged_values
    outside = [Facing({"tool": 1, "d_start": 66, "d_end": -0.4, "z_start": 1, "z_end": 0,
                       "ap": 0.5}),
               LongTurning({"tool": 1, "d_start": 64, "d_end": 40, "z_start": 0, "z_end": -30})]
    assert contour_text(outside, [1, 2]).split() == ["X0", "Z0", "X40", "Z0", "X40", "Z-30",
                                                     "X64", "Z-30"]
    assert merged_values(outside, [1, 2])["ap"] == 1.5     # cutting data of the long turning
    inside = [Facing({"tool": 1, "side": "inside", "d_start": 18, "d_end": 40, "z_start": 1,
                      "z_end": 0}),
              LongTurning({"tool": 1, "side": "inside", "d_start": 20, "d_end": 30,
                           "z_start": 0, "z_end": -20})]
    assert contour_text(inside, [1, 2]).split() == ["X40", "Z0", "X30", "Z0", "X30", "Z-20",
                                                    "X20", "Z-20"]
    finish = FinishContour({"tool": 1, "first": 1, "last": 2})
    result = Program(Machine(), outside + [finish], stock=Stock({"D": 66})).generate()
    assert not result.errors, result.errors


def test_gcode_highlighting_groups_words_like_linuxcnc():
    from drehzyklen.gcodehighlight import tokenize

    def kinds(line):
        return [(line[start:end], kind) for start, end, kind in tokenize(line)]

    assert kinds("N10 G0 X20.5 Z2 (approach)") == [
        ("N10", "line_number"), ("G0", "motion"), ("X20.5", "coordinate"), ("Z2", "coordinate"),
        ("(approach)", "comment")]
    assert kinds("M3 S1200 M8 G96 M30") == [("M3", "spindle"), ("S1200", "feed"),
                                            ("M8", "coolant"), ("G96", "modal"), ("M30", "stop")]
    assert kinds("G1 X#<d> F0.2 ; rest") == [("G1", "motion"), ("X", "coordinate"),
                                              ("#<d>", "variable"), ("F0.2", "feed"),
                                              ("; rest", "comment")]
    assert kinds("o100 if [#1 GT 2]") == [("o100 if", "flow"), ("#1", "variable"),
                                          ("GT", "math")]
    assert kinds("(MSG, check the tool)") == [("(MSG, check the tool)", "message")]
    assert kinds("T0101 M6 G33.1 K1.5") == [("T0101", "tool"), ("M6", "tool"),
                                            ("G33.1", "motion"), ("K1.5", "coordinate")]
    # every line of the example program is split without overlaps
    with open(os.path.join(os.path.dirname(__file__), "..", "beispiel.ngc")) as handle:
        for line in handle:
            end = 0
            for start, stop, _kind in tokenize(line):
                assert start >= end and stop > start
                end = stop


if __name__ == "__main__":
    for name, function in list(globals().items()):
        if name.startswith("test_"):
            function()
            print("ok ", name)
