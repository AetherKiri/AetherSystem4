#!/usr/bin/env python3
"""Native ASan/UBSan regression tests for GitHub Issue #198 (Dohna Dohna + Quick Restart):

1. Customer gift tag orange hover stuck after modal opens/closes:
   - parts_update_mouse() emits PARTS_MSG_MOUSE_LEAVE and marks dirty when a hovered
     parts_v2 part loses active controller or becomes invisible.
   - PE_SetEnableInputProcess(no, false) emits PARTS_MSG_MOUSE_LEAVE and marks dirty
     when disabling input on a hovered parts_v2 part.
2. Post-drag click firing after dragging a character:
   - parts_update_mouse() defers release for active drag_parts (no premature click
     sound, clicked_parts, or MOUSE_CLICK).
   - PE_UpdateInputState() emits DROPPED/DROP_LEAVE and DRAG_END *before* MOUSE_CLICK
     and KEY_UP, using ("ii", VK_LBUTTON, drop_target ? 0 : 1) on AIN v14,
     ("ib", VK_LBUTTON, false) on AIN v12, and ("i", VK_LBUTTON) on AIN v11.
   - Dohna Dohna PartsStateEventProvider simulation suppresses OnClickEvent after drag,
     while normal non-drag taps still fire click sound, clicked_parts, and MOUSE_CLICK.
3. Quick Restart Game (deferred safe VM reset):
   - vm_request_reset() / vm_execute() defers vm_reset() until top-level execution
     (vm_reset_armed && vm_execute_depth == 1), never longjmping from nested vm_call().
   - xsystem35 escalayer_modifier.c handles "sys35_restart_game" on any game (including
     games without modifier support), clears queued actions, triggers nact_quit(true),
     and resets pending_restart on escalayer_modifier_reset().
"""
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

XSYS4 = Path(__file__).resolve().parents[2]
ROOT = XSYS4.parent
XSYS35_SRC = (ROOT / ("AetherSystem35" if (ROOT / "AetherSystem35").is_dir() else "xsystem35") / "src")


def extract_function(path: Path, signature_prefix: str) -> str:
    src = path.read_text(encoding="utf-8")
    pattern = re.compile(rf"^{re.escape(signature_prefix)}[^;{{}}]*\{{", re.MULTILINE)
    m = pattern.search(src)
    if not m:
        raise AssertionError(f"Function not found: {signature_prefix} in {path}")
    start = m.start()
    brace = src.index("{", start)
    depth = 0
    i = brace
    in_str = None
    in_line_comment = False
    in_block_comment = False
    while i < len(src):
        ch = src[i]
        nxt = src[i + 1] if i + 1 < len(src) else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
        elif in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 1
        elif in_str:
            if ch == "\\":
                i += 1
            elif ch == in_str:
                in_str = None
        else:
            if ch == "/" and nxt == "/":
                in_line_comment = True
                i += 1
            elif ch == "/" and nxt == "*":
                in_block_comment = True
                i += 1
            elif ch in ('"', "'"):
                in_str = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return src[start : i + 1]
        i += 1
    raise AssertionError(f"Unbalanced braces for {signature_prefix}")


def compile_and_run(c_source: str, extra_sources=(), extra_flags=(), libs=()) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "harness.c"
        exe = Path(tmp) / "harness"
        src.write_text(c_source, encoding="utf-8")
        cmd = [
            "cc",
            "-std=gnu11",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-O1",
            "-g",
            "-fsanitize=address,undefined",
            "-fno-omit-frame-pointer",
            *extra_flags,
            str(src),
            *[str(p) for p in extra_sources],
            "-o",
            str(exe),
            *libs,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise AssertionError(f"Compile failed:\n{res.stderr}")
        run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
        if run.returncode != 0:
            raise AssertionError(f"Run failed ({run.returncode}):\nSTDOUT:\n{run.stdout}\nSTDERR:\n{run.stderr}")
        return run.stdout.strip()


def _pkg_flags(pkg: str, flag: str):
    out = subprocess.check_output(["pkg-config", flag, pkg], text=True).strip()
    return out.split() if out else []


class DohnaIssue198RegressionTests(unittest.TestCase):
    def test_hover_leave_and_drag_release_ordering_real_c(self):
        input_c = XSYS4 / "src" / "parts" / "input.c"
        fn_update_mouse = extract_function(input_c, "static void parts_update_mouse(")
        fn_update_drop = extract_function(input_c, "static void update_drop_target(")
        fn_drag_end = extract_function(input_c, "static void notify_drag_end(")
        fn_update_input = extract_function(input_c, "void PE_UpdateInputState(")
        fn_set_enable = extract_function(input_c, "void PE_SetEnableInputProcess(")

        harness = (
            r"""
#include <assert.h>
#include <math.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { int x, y; } Point;
typedef struct { float x, y; } SDL_FPoint;
typedef struct { int size; } string_t;
struct string { int size; };
struct ain { int version; };
static struct ain g_ain = { .version = 14 };
static struct ain *ain = &g_ain;

enum {
	VK_LBUTTON = 1,
	VK_RBUTTON = 2,
	VK_MBUTTON = 4,
	VK_BACK = 8,
	VK_NR_KEYCODES = 16,
};

enum {
	PARTS_STATE_DEFAULT = 0,
	PARTS_STATE_HOVERED = 1,
	PARTS_STATE_CLICKED = 2,
};

enum {
	PARTS_MSG_MOUSE_ENTER = 1,
	PARTS_MSG_MOUSE_ON = 2,
	PARTS_MSG_MOUSE_LEAVE = 3,
	PARTS_MSG_MOUSE_MOVE = 4,
	PARTS_MSG_MOUSE_CLICK = 5,
	PARTS_MSG_MOUSE_WHEEL = 6,
	PARTS_MSG_KEY_TRIGGER = 7,
	PARTS_MSG_KEY_DOWN = 8,
	PARTS_MSG_KEY_PRESS = 9,
	PARTS_MSG_KEY_UP = 10,
	PARTS_MSG_DRAG_BEGIN = 11,
	PARTS_MSG_DRAGGING = 12,
	PARTS_MSG_DRAG_END = 13,
	PARTS_MSG_DROP_ENTER = 14,
	PARTS_MSG_DROP_ON = 15,
	PARTS_MSG_DROP_LEAVE = 16,
	PARTS_MSG_DROPPED = 17,
	PARTS_MSG_SWIPE_BEGIN = 18,
	PARTS_MSG_SWIPING = 19,
	PARTS_MSG_SWIPE_END = 20,
};

struct parts_widget {
	bool enabled;
	bool checked;
};

struct parts_scrollbar {
	int pressed;
};

struct parts {
	int no;
	int controller_no;
	int delegate_index;
	int linked_from;
	int component_type;
	int swipe_type;
	bool enable_input;
	bool visible;
	bool is_hovered;
	int hover_time;
	bool clickable;
	bool draggable;
	bool pass_cursor;
	bool wheelable;
	int state;
	int x, y, w, h;
	struct { SDL_FPoint pos; } local;
	struct parts_widget *widget;
	struct parts_scrollbar *scrollbar;
	int dirty_count;
};

static struct parts *g_parts[8];
static int g_nr_parts = 0;

#define PARTS_LIST_FOREACH_REVERSE(p) \
	for (int _i = g_nr_parts - 1; _i >= 0 && ((p) = g_parts[_i], 1); _i--)

static struct { int active; int overlay_id; int nr_controllers; int ids[4]; } ctrl_stack = { .active = 0, .overlay_id = -1, .nr_controllers = 1, .ids = {0} };
static bool parts_v2 = true;
static bool parts_began_click = true;
static bool parts_input_enabled = true;
static bool game_dohnadohna = true;
static bool game_rance10 = false;
static bool prev_clicking = false;
static bool prev_rclicking = false;
static bool prev_mclicking = false;
static bool whole_lclick_down = false;
static bool whole_rclick_down = false;
static bool whole_mclick_down = false;
static bool whole_key_down[VK_NR_KEYCODES];
static int whole_key_repeat_ms[VK_NR_KEYCODES];
static bool whole_key_repeating[VK_NR_KEYCODES];
static int click_down_parts = 0;
static int click_down_repeat_ms = 0;
static bool click_down_repeating = false;
static int clicked_parts = 0;
static bool click_fired_this_frame = false;
static bool parts_hold_active = false;
static Point parts_prev_pos = {0, 0};
static Point press_start_pos = {0, 0};
static int press_hold_ms = 0;
static struct parts *drag_parts = NULL;
static bool is_dragging = false;
static SDL_FPoint drag_initial_pos = {0, 0};
static Point drag_start_cursor = {0, 0};
static struct parts *drop_target = NULL;
static struct parts *swipe_candidate = NULL;
static struct parts *swipe_parts = NULL;
static bool is_swiping = false;
static bool swipe_inertia = false;
static Point swipe_begin_pos = {0, 0};
static SDL_FPoint swipe_cur_posf = {0, 0};
static SDL_FPoint swipe_vel = {0, 0};
static int swipe_idle_ms = 0;
static struct parts *text_box_focus = NULL;
static struct string *click_miss_sound_name = NULL;
static int engine_dirty_count = 0;
static int click_sound_count = 0;
static Point mock_mouse_pos = {0, 0};
static bool mock_keys[VK_NR_KEYCODES];

typedef struct {
	int parts_no;
	int msg_type;
	char fmt[16];
	int args[6];
} LoggedMsg;

static LoggedMsg msg_log[128];
static int msg_count = 0;

static void clear_msgs(void) { msg_count = 0; }

static void parts_msg_push(struct parts *p, int type, const char *fmt, ...)
{
	assert(msg_count < 128);
	LoggedMsg *m = &msg_log[msg_count++];
	memset(m, 0, sizeof(*m));
	m->parts_no = p ? p->no : 0;
	m->msg_type = type;
	snprintf(m->fmt, sizeof(m->fmt), "%s", fmt ? fmt : "");
	va_list ap;
	va_start(ap, fmt);
	for (int i = 0; fmt && fmt[i] && i < 6; i++) {
		m->args[i] = va_arg(ap, int);
	}
	va_end(ap);
}

static struct parts *parts_try_get(int no)
{
	for (int i = 0; i < g_nr_parts; i++)
		if (g_parts[i]->no == no)
			return g_parts[i];
	return NULL;
}
static struct parts *parts_get(int no) { struct parts *p = parts_try_get(no); assert(p); return p; }
static bool parts_is_visible(struct parts *p) { return p->visible; }
static void parts_dirty(struct parts *p) { p->dirty_count++; }
static void parts_engine_dirty(void) { engine_dirty_count++; }
static void parts_set_state(struct parts *p, int st) { p->state = st; }
static void parts_set_posf(struct parts *p, SDL_FPoint pos) { p->local.pos = pos; p->x = (int)pos.x; p->y = (int)pos.y; }
static void parts_input_reset_part(struct parts *p) { if (drag_parts == p) drag_parts = NULL; }
static bool parts_needs_mouse_hittest(struct parts *p) { (void)p; return true; }
static bool parts_hittest(struct parts *p, int st, Point pos)
{
	(void)st;
	return pos.x >= p->x && pos.x < p->x + p->w && pos.y >= p->y && pos.y < p->y + p->h;
}
static void parts_scrollbar_input(struct parts *p, Point pos, bool h, bool c, bool e, int t, int w)
{
	(void)p; (void)pos; (void)h; (void)c; (void)e; (void)t; (void)w;
}
static void parts_play_sound(struct parts *p, int st)
{
	(void)p;
	if (st == PARTS_STATE_CLICKED) click_sound_count++;
}
static void parts_widget_check(struct parts *p, bool c) { if (p->widget) p->widget->checked = c; }
static void PE_SetFocus(int no) { (void)no; }
static void parts_set_focus(struct parts *p, bool f) { (void)p; (void)f; }
static void parts_clear_focus(int ctrl) { (void)ctrl; }
static void parts_update_focus(int ctrl) { (void)ctrl; }
static void text_box_set_focus(struct parts *p) { text_box_focus = p; }
static void text_box_update_focus(void) {}
static void reset_whole_key_state(void) { memset(whole_key_down, 0, sizeof(whole_key_down)); }
static bool text_box_can_edit(struct parts *p) { (void)p; return false; }
static void input_parts_poll_begin(bool a) { (void)a; }
static void input_notify_parts_poll(bool a, bool b) { (void)a; (void)b; }
static void input_cancel_long_touch(void) {}
static uint64_t input_take_long_touch_click_cancel(void) { return 0; }
static void update_touch_click_capture(bool cur) { (void)cur; }
static void mouse_get_pos(int *x, int *y) { *x = mock_mouse_pos.x; *y = mock_mouse_pos.y; }
static void mouse_get_wheel(int *f, int *b) { *f = 0; *b = 0; }
static bool key_is_down(int vk) { return vk >= 0 && vk < VK_NR_KEYCODES ? mock_keys[vk] : false; }
static struct parts *find_swipe_target(Point pos) { (void)pos; return NULL; }
static bool parts_key_repeat_advance(int *ms, bool *rep, int dt) { (void)ms; (void)rep; (void)dt; return false; }
static void kiwi_play_system_sound(struct string *s) { (void)s; }
static void swipe_state_reset(void) { is_swiping = false; swipe_inertia = false; swipe_parts = NULL; swipe_candidate = NULL; }
static void drag_state_reset(void) { is_dragging = false; drag_parts = NULL; drop_target = NULL; }
"""
            + fn_update_mouse
            + "\n"
            + fn_update_drop
            + "\n"
            + fn_drag_end
            + "\n"
            + fn_update_input
            + "\n"
            + fn_set_enable
            + r"""

static int find_msg(int parts_no, int type, int start)
{
	for (int i = start; i < msg_count; i++) {
		if (msg_log[i].parts_no == parts_no && msg_log[i].msg_type == type)
			return i;
	}
	return -1;
}

static void reset_env(void)
{
	g_nr_parts = 0;
	ctrl_stack.active = 0;
	parts_v2 = true;
	parts_began_click = true;
	parts_input_enabled = true;
	prev_clicking = prev_rclicking = prev_mclicking = false;
	whole_lclick_down = whole_rclick_down = whole_mclick_down = false;
	memset(whole_key_down, 0, sizeof(whole_key_down));
	click_down_parts = 0;
	clicked_parts = 0;
	click_fired_this_frame = false;
	drag_state_reset();
	swipe_state_reset();
	engine_dirty_count = 0;
	click_sound_count = 0;
	memset(mock_keys, 0, sizeof(mock_keys));
	mock_mouse_pos = (Point){0, 0};
	parts_prev_pos = (Point){0, 0};
	clear_msgs();
}

static void test_bug1_hover_leave_on_modal_and_disable(void)
{
	reset_env();
	struct parts link = { .no = 10, .enable_input = true, .visible = true, .linked_from = -1 };
	struct parts tag = {
		.no = 20, .controller_no = 0, .linked_from = 10,
		.enable_input = true, .visible = true, .clickable = true,
		.x = 100, .y = 100, .w = 80, .h = 40,
	};
	g_parts[0] = &link;
	g_parts[1] = &tag;
	g_nr_parts = 2;

	/* Frame 1: cursor enters customer gift tag */
	mock_mouse_pos = (Point){120, 120};
	PE_UpdateInputState(16);
	assert(tag.is_hovered);
	assert(find_msg(20, PARTS_MSG_MOUSE_ENTER, 0) >= 0);

	/* Frame 2: SceneCustomerPresent pushes a new controller while cursor stays at (120, 120) */
	clear_msgs();
	int dirty_before = engine_dirty_count;
	int link_dirty_before = link.dirty_count;
	ctrl_stack.active = 1;
	PE_UpdateInputState(16);
	assert(!tag.is_hovered);
	assert(tag.state == PARTS_STATE_DEFAULT);
	assert(engine_dirty_count > dirty_before);
	assert(link.dirty_count > link_dirty_before);
	int leave_idx = find_msg(20, PARTS_MSG_MOUSE_LEAVE, 0);
	assert(leave_idx >= 0);
	assert(msg_log[leave_idx].args[0] == 120 && msg_log[leave_idx].args[1] == 120);

	/* Frame 3: staying on controller 1 does not double-emit MOUSE_LEAVE */
	clear_msgs();
	PE_UpdateInputState(16);
	assert(find_msg(20, PARTS_MSG_MOUSE_LEAVE, 0) < 0);

	/* Re-hover on controller 0, then hide tag -> emits MOUSE_LEAVE */
	ctrl_stack.active = 0;
	clear_msgs();
	PE_UpdateInputState(16);
	assert(tag.is_hovered);
	clear_msgs();
	tag.visible = false;
	PE_UpdateInputState(16);
	assert(!tag.is_hovered);
	assert(find_msg(20, PARTS_MSG_MOUSE_LEAVE, 0) >= 0);

	/* Re-hover, then PE_SetEnableInputProcess(20, false) -> emits MOUSE_LEAVE */
	tag.visible = true;
	clear_msgs();
	PE_UpdateInputState(16);
	assert(tag.is_hovered);
	clear_msgs();
	dirty_before = engine_dirty_count;
	PE_SetEnableInputProcess(20, false);
	assert(!tag.is_hovered);
	assert(engine_dirty_count > dirty_before);
	leave_idx = find_msg(20, PARTS_MSG_MOUSE_LEAVE, 0);
	assert(leave_idx >= 0);
	assert(msg_log[leave_idx].args[0] == 120 && msg_log[leave_idx].args[1] == 120);
}

static void run_drag_scenario(int ain_ver, bool drop_on_target)
{
	reset_env();
	g_ain.version = ain_ver;
	struct parts slot = {
		.no = 2, .controller_no = 0, .linked_from = -1,
		.enable_input = true, .visible = true, .clickable = true,
		.x = 300, .y = 100, .w = 100, .h = 100,
	};
	struct parts chara = {
		.no = 1, .controller_no = 0, .linked_from = -1,
		.enable_input = true, .visible = true, .clickable = true, .draggable = true,
		.x = 50, .y = 100, .w = 80, .h = 80,
		.local = { .pos = {50.0f, 100.0f} },
	};
	g_parts[0] = &slot;
	g_parts[1] = &chara;
	g_nr_parts = 2;

	/* Frame 1: hover + mouse down on chara */
	mock_mouse_pos = (Point){80, 120};
	mock_keys[VK_LBUTTON] = true;
	PE_UpdateInputState(16);
	assert(click_down_parts == 1 && drag_parts == &chara && !is_dragging);

	/* Frame 2: drag to target slot (or empty space) */
	clear_msgs();
	mock_mouse_pos = drop_on_target ? (Point){340, 140} : (Point){200, 300};
	PE_UpdateInputState(16);
	assert(is_dragging);
	assert(find_msg(1, PARTS_MSG_DRAG_BEGIN, 0) >= 0);
	if (drop_on_target)
		assert(drop_target == &slot);
	else
		assert(drop_target == NULL);

	/* Frame 3: release mouse while draggable chara is right under cur_pos */
	clear_msgs();
	click_sound_count = 0;
	clicked_parts = 0;
	mock_keys[VK_LBUTTON] = false;
	PE_UpdateInputState(16);

	/* No premature click sound or clicked_parts */
	assert(click_sound_count == 0);
	assert(clicked_parts == 0);

	int idx_drag_end = find_msg(1, PARTS_MSG_DRAG_END, 0);
	int idx_click = find_msg(1, PARTS_MSG_MOUSE_CLICK, 0);
	int idx_keyup = find_msg(1, PARTS_MSG_KEY_UP, 0);
	assert(idx_drag_end >= 0);
	assert(idx_click > idx_drag_end);
	assert(idx_keyup > idx_click);

	if (drop_on_target) {
		int idx_dropped = find_msg(2, PARTS_MSG_DROPPED, 0);
		int idx_drop_leave = find_msg(2, PARTS_MSG_DROP_LEAVE, 0);
		assert(idx_dropped >= 0 && idx_dropped < idx_drag_end);
		assert(idx_drop_leave > idx_dropped && idx_drop_leave < idx_drag_end);
	}

	if (ain_ver >= 14) {
		assert(strcmp(msg_log[idx_drag_end].fmt, "ii") == 0);
		assert(msg_log[idx_drag_end].args[0] == VK_LBUTTON);
		assert(msg_log[idx_drag_end].args[1] == (drop_on_target ? 0 : 1));
	} else if (ain_ver >= 12) {
		assert(strcmp(msg_log[idx_drag_end].fmt, "ib") == 0);
		assert(msg_log[idx_drag_end].args[0] == VK_LBUTTON);
		assert(msg_log[idx_drag_end].args[1] == 0);
	} else {
		assert(strcmp(msg_log[idx_drag_end].fmt, "i") == 0);
		assert(msg_log[idx_drag_end].args[0] == VK_LBUTTON);
	}

	/* Simulate Dohna Dohna PartsStateEventProvider on the emitted message queue */
	if (ain_ver >= 14) {
		bool next_click_disable = false;
		int dohna_click_events = 0;
		for (int i = 0; i < msg_count; i++) {
			if (msg_log[i].parts_no != 1) continue;
			if (msg_log[i].msg_type == PARTS_MSG_DRAG_END) {
				int end_mode = msg_log[i].args[1];
				if (end_mode == 0 || end_mode == 1 || end_mode == 2)
					next_click_disable = true;
			} else if (msg_log[i].msg_type == PARTS_MSG_MOUSE_CLICK) {
				if (next_click_disable) {
					next_click_disable = false;
				} else {
					dohna_click_events++;
				}
			}
		}
		assert(dohna_click_events == 0);
		assert(!next_click_disable);
	}
}

static void test_normal_click_without_drag(void)
{
	reset_env();
	g_ain.version = 14;
	struct parts btn = {
		.no = 7, .controller_no = 0, .linked_from = -1,
		.enable_input = true, .visible = true, .clickable = true, .draggable = true,
		.x = 50, .y = 50, .w = 80, .h = 40,
		.local = { .pos = {50.0f, 50.0f} },
	};
	g_parts[0] = &btn;
	g_nr_parts = 1;

	mock_mouse_pos = (Point){70, 65};
	mock_keys[VK_LBUTTON] = true;
	PE_UpdateInputState(16);

	clear_msgs();
	mock_keys[VK_LBUTTON] = false;
	PE_UpdateInputState(16);
	assert(click_sound_count == 1);
	assert(clicked_parts == 7);
	assert(find_msg(7, PARTS_MSG_DRAG_END, 0) < 0);
	assert(find_msg(7, PARTS_MSG_MOUSE_CLICK, 0) >= 0);
	assert(find_msg(7, PARTS_MSG_KEY_UP, 0) >= 0);
}

static void test_ain_lt11_drag_and_ain_ge11_jittery_checkbox(void)
{
	/* AIN < 11: dragged clickable part must still deliver MOUSE_CLICK and KEY_UP */
	reset_env();
	g_ain.version = 8;
	struct parts item = {
		.no = 3, .controller_no = 0, .linked_from = -1,
		.enable_input = true, .visible = true, .clickable = true, .draggable = true,
		.x = 50, .y = 50, .w = 80, .h = 80,
		.local = { .pos = {50.0f, 50.0f} },
	};
	g_parts[0] = &item;
	g_nr_parts = 1;

	mock_mouse_pos = (Point){80, 80};
	mock_keys[VK_LBUTTON] = true;
	PE_UpdateInputState(16);
	mock_mouse_pos = (Point){100, 90};
	PE_UpdateInputState(16);
	assert(is_dragging);

	clear_msgs();
	mock_keys[VK_LBUTTON] = false;
	PE_UpdateInputState(16);
	assert(clicked_parts == 3);
	assert(click_sound_count == 1);
	assert(find_msg(3, PARTS_MSG_MOUSE_CLICK, 0) >= 0);
	assert(find_msg(3, PARTS_MSG_KEY_UP, 0) >= 0);
	assert(find_msg(3, PARTS_MSG_DRAG_END, 0) >= 0);

	/* AIN >= 11: non-draggable checkbox with 4px mobile touch jitter still toggles */
	reset_env();
	g_ain.version = 12;
	struct parts_widget cb_widget = { .enabled = true, .checked = false };
	struct parts cb = {
		.no = 9, .controller_no = 0, .linked_from = -1,
		.enable_input = true, .visible = true, .clickable = true, .draggable = false,
		.component_type = 1, .widget = &cb_widget,
		.x = 40, .y = 40, .w = 60, .h = 40,
	};
	g_parts[0] = &cb;
	g_nr_parts = 1;

	mock_mouse_pos = (Point){60, 60};
	mock_keys[VK_LBUTTON] = true;
	PE_UpdateInputState(16);
	mock_mouse_pos = (Point){65, 60}; /* 5px finger drift triggers is_dragging on AIN >= 11 */
	PE_UpdateInputState(16);
	assert(is_dragging);

	clear_msgs();
	mock_keys[VK_LBUTTON] = false;
	PE_UpdateInputState(16);
	assert(cb_widget.checked == true);
	assert(clicked_parts == 9);
	assert(click_sound_count == 1);
	assert(find_msg(9, PARTS_MSG_MOUSE_CLICK, 0) > find_msg(9, PARTS_MSG_DRAG_END, 0));

	/* AIN 14 (Dohna Dohna): non-draggable checkbox toggles on jitter, while card stays silent */
	reset_env();
	g_ain.version = 14;
	game_dohnadohna = true;
	cb_widget.checked = false;
	g_parts[0] = &cb;
	g_nr_parts = 1;
	mock_mouse_pos = (Point){60, 60};
	mock_keys[VK_LBUTTON] = true;
	PE_UpdateInputState(16);
	mock_mouse_pos = (Point){65, 60};
	PE_UpdateInputState(16);
	assert(is_dragging);
	clear_msgs();
	mock_keys[VK_LBUTTON] = false;
	PE_UpdateInputState(16);
	assert(cb_widget.checked == true);
	assert(clicked_parts == 9);
}

int main(void)
{
	test_bug1_hover_leave_on_modal_and_disable();
	run_drag_scenario(14, true);
	run_drag_scenario(14, false);
	run_drag_scenario(12, true);
	run_drag_scenario(12, false);
	run_drag_scenario(11, true);
	test_normal_click_without_drag();
	test_ain_lt11_drag_and_ain_ge11_jittery_checkbox();
	puts("OK");
	return 0;
}
"""
        )
        out = compile_and_run(harness, libs=["-lm"])
        self.assertEqual(out, "OK")

    def test_vm_deferred_reset_depth_and_armed_guard(self):
        vm_c = XSYS4 / "src" / "vm.c"
        fn_req = extract_function(vm_c, "void vm_request_reset(")
        fn_chk = extract_function(vm_c, "bool vm_reset_requested(")
        fn_exec = extract_function(vm_c, "static void vm_execute(")

        harness = (
            r"""
#include <assert.h>
#include <setjmp.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#define unlikely(x) (x)
#define VM_RETURN 0xffffffffu
#define OPTYPE_MASK 0xc000u
#define NR_OPCODES 4

struct ain { size_t code_size; };
struct instruction { int ip_inc; };

static struct ain g_ain = { .code_size = 64 };
static struct ain *ain = &g_ain;
static struct instruction instructions[NR_OPCODES] = { {2}, {2}, {2}, {2} };
static uint32_t instr_ptr = 0;
static atomic_bool vm_pending_reset = false;
static bool vm_reset_armed = false;
static int vm_execute_depth = 0;
static jmp_buf test_jmp;
static int reset_calls = 0;
static int nested_ran = 0;
static int top_ops = 0;

static void vm_execute(void);

static _Noreturn void vm_reset(void)
{
	reset_calls++;
	longjmp(test_jmp, 1);
}

static void stack_ensure(size_t n) { (void)n; }
static uint16_t get_opcode(uint32_t ip) { return (uint16_t)(ip / 2); }
static int instruction_width(uint16_t op) { (void)op; return 2; }
#define VM_ERROR(...) abort()

static uint16_t execute_instruction(uint16_t op)
{
	if (op == 0) {
		/* Top-level op 0 calls a nested vm_execute() (e.g. modifier_on_frame or destructor) */
		top_ops++;
		uint32_t saved = instr_ptr;
		instr_ptr = 2; /* op 1 inside nested vm_execute */
		vm_execute();
		instr_ptr = saved;
		return 0;
	}
	if (op == 1) {
		/* Inside nested vm_execute (depth == 2): request reset! Must NOT longjmp yet. */
		nested_ran++;
		atomic_store_explicit(&vm_pending_reset, true, memory_order_release);
		instr_ptr = VM_RETURN - 2; /* after ip_inc (+2) becomes VM_RETURN */
		return 1;
	}
	if (op == 2) {
		/* Unarmed test step */
		top_ops++;
		instr_ptr = VM_RETURN - 2;
		return 2;
	}
	abort();
}
"""
            + fn_req
            + "\n"
            + fn_chk
            + "\n"
            + fn_exec
            + r"""

int main(void)
{
	/* Case 1: unarmed (before ain->main) -> vm_request_reset() must NOT trigger vm_reset() */
	vm_reset_armed = false;
	vm_execute_depth = 0;
	vm_request_reset();
	assert(vm_reset_requested());
	instr_ptr = 4; /* op 2 */
	if (setjmp(test_jmp) != 0)
		abort();
	vm_execute();
	assert(reset_calls == 0);
	assert(top_ops == 1);
	assert(vm_execute_depth == 0);
	assert(vm_reset_requested()); /* still pending until armed main runs */

	/* Case 2: armed + nested vm_execute() requests reset -> nested unwinds cleanly,
	   then top-level vm_execute() triggers vm_reset() on next loop iteration! */
	atomic_store_explicit(&vm_pending_reset, false, memory_order_release);
	vm_reset_armed = true;
	vm_execute_depth = 0;
	instr_ptr = 0; /* op 0 -> nested op 1 -> requests reset */
	if (setjmp(test_jmp) == 0) {
		vm_execute();
		abort(); /* should have jumped via vm_reset() */
	}
	assert(nested_ran == 1);
	assert(reset_calls == 1);
	assert(!vm_reset_requested());

	puts("OK");
	return 0;
}
"""
        )
        out = compile_and_run(harness)
        self.assertEqual(out, "OK")

    def test_xsystem35_restart_game_action_real_c(self):
        sdl_cflags = _pkg_flags("sdl2", "--cflags")
        sdl_libs = _pkg_flags("sdl2", "--libs")
        harness = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "nact.h"
#include "variable.h"
#include "escalayer_modifier.h"

NACTINFO nact_data;
NACTINFO *nact = &nact_data;
static int quit_calls = 0;
static bool last_restart = false;

void nact_quit(bool restart)
{
	quit_calls++;
	last_restart = restart;
	nact->is_quit = true;
	nact->restart = restart;
}
void sys_message(int lv, char *fmt, ...) { (void)lv; (void)fmt; }
void sys_error(char *fmt, ...) { (void)fmt; abort(); }
bool ald_exists(DRIFILETYPE t, int no) { (void)t; (void)no; return false; }
dridata *ald_getdata(DRIFILETYPE t, int no) { (void)t; (void)no; return NULL; }
void ald_freedata(dridata *d) { (void)d; }

int main(void)
{
	memset(&nact_data, 0, sizeof(nact_data));
	v_init();
	escalayer_modifier_reset(true);

	/* Even when no modifier game matches (S35_GAME_NONE), sys35_restart_game must trigger nact_quit(true). */
	assert(strcmp(xsystem35_modifier_current_game(), "") == 0);
	xsystem35_modifier_apply_action("esc_heal");
	xsystem35_modifier_apply_action("sys35_restart_game");
	assert(quit_calls == 0);
	escalayer_modifier_tick();
	assert(quit_calls == 1);
	assert(last_restart == true);
	assert(nact->is_quit && nact->restart);

	/* Subsequent tick does not double-fire restart. */
	nact->is_quit = false;
	nact->restart = false;
	escalayer_modifier_tick();
	assert(quit_calls == 1);
	assert(!nact->is_quit);

	/* Session reset clears any queued pending_restart before tick runs. */
	xsystem35_modifier_apply_action("sys35_restart_game");
	escalayer_modifier_reset(true);
	escalayer_modifier_tick();
	assert(quit_calls == 1);
	assert(!nact->is_quit);

	puts("OK");
	return 0;
}
"""
        with tempfile.TemporaryDirectory() as inc_tmp:
            (Path(inc_tmp) / "config.h").write_text(
                "#define XSYSTEM35_SDL_VERSION 2\n#define ENABLE_SDL 1\n#define USE_SDL_TTF 1\n",
                encoding="utf-8",
            )
            out = compile_and_run(
                harness,
                extra_sources=[
                    XSYS35_SRC / "escalayer_modifier.c",
                    XSYS35_SRC / "variable.c",
                    XSYS35_SRC / "utfsjis.c",
                    XSYS35_SRC / "cJSON.c",
                ],
                extra_flags=[
                    "-Wno-pointer-sign",
                    "-Wno-unused-function",
                    "-Wno-sign-compare",
                    "-I", inc_tmp,
                    "-I", str(XSYS35_SRC),
                    *sdl_cflags,
                ],
                libs=[*sdl_libs, "-lpthread", "-lm"],
            )
        self.assertEqual(out, "OK")

    def test_modifier_restart_api_and_ain_init_cleanup(self):
        mod_c = XSYS4 / "src" / "modifier.c"
        on_init = extract_function(mod_c, "void modifier_on_ain_init(")
        restart_fn = extract_function(mod_c, "void modifier_api_restart_game(")
        self.assertIn("s_in_modifier_frame = false;", on_init)
        self.assertIn("modifier_clear_actions_locked();", on_init)
        self.assertIn("input_set_touch_ctrl_skip(false);", restart_fn)
        self.assertIn("modifier_clear_actions_locked();", restart_fn)
        self.assertIn("vm_request_reset();", restart_fn)


if __name__ == "__main__":
    unittest.main()
