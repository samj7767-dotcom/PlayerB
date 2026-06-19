import sys
import tkinter as tk
from tkinter import filedialog, messagebox
import threading
import math
import time
import io
import os
from pathlib import Path
from PIL import Image, ImageTk, ImageDraw, ImageFont, ImageFilter

from library import scan_folder, load_library, save_library, format_duration, get_album_art
from player_engine import PlayerEngine
from converter import convert_to_mp3, ffmpeg_available
from itunes_scanner import get_art_for_track, enrich_tracks

# ── Platform fonts ─────────────────────────────────────────────────────────────
_MAC = sys.platform == 'darwin'
FONT_UI    = 'Helvetica Neue' if _MAC else 'Helvetica'
FONT_MONO  = 'Menlo'          if _MAC else 'Courier'
FONT_EMOJI = 'Apple Color Emoji' if _MAC else 'Segoe UI Emoji'

# ── Dimensions ────────────────────────────────────────────────────────────────
W, H = 310, 560
SCREEN_X, SCREEN_Y = 28, 68
SCREEN_W, SCREEN_H = 254, 170
WHEEL_CX, WHEEL_CY = 155, 422
WHEEL_R = 90
WHEEL_INNER_R = 32

CACHE_PATH = str(Path(__file__).parent / '.library_cache.json')

# ── Colors ─────────────────────────────────────────────────────────────────────
CLR_BODY        = '#E8E8E8'
CLR_BODY_DARK   = '#C0C0C0'
CLR_SCREEN_BG   = '#000000'
CLR_SCREEN_HL   = '#2563EB'
CLR_SCREEN_TXT  = '#FFFFFF'
CLR_SCREEN_DIM  = '#888888'
CLR_WHEEL       = '#D0D0D0'
CLR_WHEEL_DARK  = '#A8A8A8'
CLR_WHEEL_BTN   = '#C8C8C8'
CLR_CENTER      = '#F0F0F0'
CLR_APPLE       = '#555555'

# ── Menu ───────────────────────────────────────────────────────────────────────
MAIN_MENU  = ['Music', 'Convert to MP3', 'Add Folder', 'Settings']
MUSIC_MENU = ['All Songs', 'Artists', 'Albums', 'Now Playing']

SCREEN_ROWS = 5


class PlayerG:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title('Player G')
        self.root.attributes('-topmost', False)

        # Drag support
        self._drag_x = 0
        self._drag_y = 0

        self.canvas = tk.Canvas(root, width=W, height=H, highlightthickness=0, bg='#1A1A1A')
        self.canvas.pack()

        # State
        self.library: list[dict] = []
        self.filtered: list[dict] = []
        self.menu_stack: list[tuple[str, list, int]] = []  # (title, items, sel)
        self.current_menu_title = 'Player G'
        self.current_menu_items = MAIN_MENU
        self.current_sel = 0
        self.scroll_offset = 0
        self.now_playing_active = False

        self.current_track_idx = -1
        self.playing_list: list[dict] = []

        self.volume = 0.8
        self.repeat = False
        self.shuffle = False

        # Album shelf (Cover Flow) mode
        self.shelf_mode = False
        self.shelf_artist = ''
        self.shelf_albums: list[str] = []
        self.shelf_idx = 0
        self._shelf_art_cache: dict[str, ImageTk.PhotoImage | None] = {}
        self._shelf_offset = 0.0
        self._came_from_shelf = False

        self.album_art_cache: dict[str, ImageTk.PhotoImage] = {}

        # Engine
        self.engine = PlayerEngine(
            on_track_end=self._on_track_end,
            on_position_update=self._on_pos_update,
        )
        self.engine.set_volume(self.volume)

        self._pos = 0.0
        self._dur = 0.0
        self._art_img: ImageTk.PhotoImage | None = None

        # Wheel scroll tracking
        self._wheel_scroll_angle = None
        self._scroll_accum = 0.0
        self._wheel_press_zone = None
        self._wheel_did_scroll = False
        self._press_region = 'body'

        self._build_static()
        self._draw_screen()

        # Load cached library
        cached = load_library(CACHE_PATH)
        if cached:
            self.library = cached
            self._set_filtered(self.library)

        self.canvas.bind('<ButtonPress-1>', self._on_press)
        self.canvas.bind('<B1-Motion>', self._on_drag_or_scroll)
        self.canvas.bind('<ButtonRelease-1>', self._on_release)
        self.canvas.bind('<Button-3>', self._context_menu)
        self.root.bind('<Escape>', lambda e: self._close())
        self.root.bind('<KeyPress>', self._on_key)

        self._animate()

    # ── Build static iPod body ─────────────────────────────────────────────────
    def _build_static(self):
        c = self.canvas

        # Shadow
        for i in range(8, 0, -1):
            alpha_hex = format(int(255 * (0.04 * i)), '02x')
            c.create_oval(i, i, W - i, H - i, outline='', fill='')  # placeholder

        # Body — rounded rect via polygon
        self._draw_rounded_rect(c, 4, 4, W - 4, H - 4, 28, CLR_BODY, CLR_BODY_DARK, width=2)

        # Screen bezel
        bx1, by1 = SCREEN_X - 8, SCREEN_Y - 10
        bx2, by2 = SCREEN_X + SCREEN_W + 8, SCREEN_Y + SCREEN_H + 10
        self._draw_rounded_rect(c, bx1, by1, bx2, by2, 6, '#1A1A1A', '#000000', width=0)

        # Screen
        self._screen_rect = c.create_rectangle(
            SCREEN_X, SCREEN_Y, SCREEN_X + SCREEN_W, SCREEN_Y + SCREEN_H,
            fill=CLR_SCREEN_BG, outline='#333333', width=1
        )

        # Apple logo
        c.create_text(W // 2, 44, text='', font=('Arial', 11), fill=CLR_APPLE)

        # Click wheel background circle
        c.create_oval(
            WHEEL_CX - WHEEL_R - 2, WHEEL_CY - WHEEL_R - 2,
            WHEEL_CX + WHEEL_R + 2, WHEEL_CY + WHEEL_R + 2,
            fill='#B0B0B0', outline='#909090', width=2
        )
        c.create_oval(
            WHEEL_CX - WHEEL_R, WHEEL_CY - WHEEL_R,
            WHEEL_CX + WHEEL_R, WHEEL_CY + WHEEL_R,
            fill=CLR_WHEEL, outline='#AAAAAA', width=1
        )

        # Wheel touch ring gradient effect (lighter inner ring)
        for r in range(WHEEL_INNER_R + 6, WHEEL_R - 4, 2):
            t = (r - WHEEL_INNER_R - 6) / (WHEEL_R - 4 - WHEEL_INNER_R - 6)
            gray = int(208 + (220 - 208) * t)
            col = f'#{gray:02x}{gray:02x}{gray:02x}'
            c.create_oval(
                WHEEL_CX - r, WHEEL_CY - r,
                WHEEL_CX + r, WHEEL_CY + r,
                outline=col, width=2
            )

        # Wheel button labels
        btn_font = (FONT_UI, 7, 'bold')
        c.create_text(WHEEL_CX, WHEEL_CY - WHEEL_R + 16, text='MENU', font=btn_font, fill='#555555')
        c.create_text(WHEEL_CX + WHEEL_R - 14, WHEEL_CY, text='▶▶', font=(FONT_UI, 8), fill='#555555')
        c.create_text(WHEEL_CX - WHEEL_R + 14, WHEEL_CY, text='◀◀', font=(FONT_UI, 8), fill='#555555')
        c.create_text(WHEEL_CX, WHEEL_CY + WHEEL_R - 16, text='▶ ‖', font=(FONT_UI, 8), fill='#555555')

        # Center button
        c.create_oval(
            WHEEL_CX - WHEEL_INNER_R, WHEEL_CY - WHEEL_INNER_R,
            WHEEL_CX + WHEEL_INNER_R, WHEEL_CY + WHEEL_INNER_R,
            fill=CLR_CENTER, outline='#CCCCCC', width=2
        )

        # Volume bar label
        c.create_text(SCREEN_X, SCREEN_Y + SCREEN_H + 18,
                      text='🔈', font=(FONT_EMOJI, 9), fill='#888888', anchor='w')
        c.create_text(SCREEN_X + SCREEN_W, SCREEN_Y + SCREEN_H + 18,
                      text='🔊', font=(FONT_EMOJI, 9), fill='#888888', anchor='e')

        # Vol bar bg
        c.create_rectangle(
            SCREEN_X + 18, SCREEN_Y + SCREEN_H + 13,
            SCREEN_X + SCREEN_W - 18, SCREEN_Y + SCREEN_H + 23,
            fill='#333333', outline='', tags='vol_bg'
        )
        self._vol_bar = c.create_rectangle(
            SCREEN_X + 18, SCREEN_Y + SCREEN_H + 13,
            SCREEN_X + 18 + int((SCREEN_W - 36) * self.volume), SCREEN_Y + SCREEN_H + 23,
            fill='#555555', outline='', tags='vol_bar'
        )

        # Traffic-light buttons (close / minimize / maximize)
        btn_actions = [self._close, self._minimize, self._toggle_topmost]
        btn_tags    = ['btn_close', 'btn_min', 'btn_max']
        btn_colors  = ['#FF5F57', '#FFBD2E', '#28C940']
        for i, (col, tag, action) in enumerate(zip(btn_colors, btn_tags, btn_actions)):
            cx = 20 + i * 14
            c.create_oval(cx - 5, 17, cx + 5, 27, fill=col, outline='', tags=tag)
            c.tag_bind(tag, '<Button-1>', lambda e, a=action: a())

        # Drag on body (top area)
        c.bind('<ButtonPress-1>', self._drag_start)
        c.bind('<B1-Motion>', self._drag_motion)

    def _draw_rounded_rect(self, c, x1, y1, x2, y2, r, fill, outline, width=1):
        pts = [
            x1 + r, y1,  x2 - r, y1,
            x2, y1,      x2, y1 + r,
            x2, y2 - r,  x2, y2,
            x2 - r, y2,  x1 + r, y2,
            x1, y2,      x1, y2 - r,
            x1, y1 + r,  x1, y1,
        ]
        c.create_polygon(pts, smooth=True, fill=fill, outline=outline, width=width)

    # ── Screen rendering ───────────────────────────────────────────────────────
    def _draw_screen(self):
        c = self.canvas
        c.delete('screen')

        if self.shelf_mode:
            self._draw_album_shelf()
        elif self.now_playing_active and self.current_track_idx >= 0:
            self._draw_now_playing()
        else:
            self._draw_menu()

    def _draw_menu(self):
        c = self.canvas
        sx, sy = SCREEN_X, SCREEN_Y
        sw, sh = SCREEN_W, SCREEN_H

        # Title bar
        c.create_rectangle(sx, sy, sx + sw, sy + 22,
                            fill='#1A4D8F', outline='', tags='screen')
        c.create_text(sx + sw // 2, sy + 11, text=self.current_menu_title,
                      font=(FONT_UI, 9, 'bold'), fill='#FFFFFF', tags='screen')

        # Battery indicator
        c.create_text(sx + sw - 6, sy + 11,
                      text='▐▌', font=(FONT_MONO, 7), fill='#AADDAA', anchor='e', tags='screen')

        # Menu rows
        row_h = (sh - 22) // SCREEN_ROWS
        items = self.current_menu_items
        visible = items[self.scroll_offset: self.scroll_offset + SCREEN_ROWS]

        for i, item in enumerate(visible):
            ry = sy + 22 + i * row_h
            abs_idx = i + self.scroll_offset
            is_sel = abs_idx == self.current_sel

            if is_sel:
                c.create_rectangle(sx + 1, ry + 1, sx + sw - 1, ry + row_h - 1,
                                   fill=CLR_SCREEN_HL, outline='', tags='screen')

            label = item if isinstance(item, str) else item.get('title', '?')
            sub = ''
            hires_badge = ''
            if isinstance(item, dict):
                artist = item.get('artist', '')
                dur = format_duration(item.get('duration', 0))
                sub = f'{artist}  {dur}' if artist else dur
                if item.get('is_hires'):
                    hires_badge = '★'
                elif item.get('ldac_compatible'):
                    hires_badge = '◈'

            txt_col = '#FFFFFF' if is_sel else CLR_SCREEN_TXT
            dim_col = '#AAAAFF' if is_sel else CLR_SCREEN_DIM

            display_label = (hires_badge + ' ' + label[:28]).strip() if hires_badge else label[:32]
            c.create_text(sx + 8, ry + row_h // 2 - (4 if sub else 0),
                          text=display_label, anchor='w',
                          font=(FONT_UI, 8, 'bold' if is_sel else 'normal'),
                          fill=('#FFDD44' if hires_badge == '★' and not is_sel else
                                '#44DDFF' if hires_badge == '◈' and not is_sel else txt_col),
                          tags='screen')

            if sub:
                c.create_text(sx + 8, ry + row_h // 2 + 6,
                              text=sub[:40], anchor='w',
                              font=(FONT_UI, 7), fill=dim_col, tags='screen')

            if isinstance(item, str) and not item.startswith('↩'):
                c.create_text(sx + sw - 8, ry + row_h // 2,
                              text='›', anchor='e',
                              font=(FONT_UI, 11), fill=dim_col, tags='screen')

        # Scrollbar
        if len(items) > SCREEN_ROWS:
            bar_h = sh - 22
            thumb_h = max(20, bar_h * SCREEN_ROWS // len(items))
            thumb_y = bar_h * self.scroll_offset // len(items)
            c.create_rectangle(sx + sw - 5, sy + 22, sx + sw - 1, sy + sh,
                               fill='#222222', outline='', tags='screen')
            c.create_rectangle(sx + sw - 4, sy + 22 + thumb_y,
                               sx + sw - 2, sy + 22 + thumb_y + thumb_h,
                               fill='#4488FF', outline='', tags='screen')

    def _draw_now_playing(self):
        c = self.canvas
        sx, sy = SCREEN_X, SCREEN_Y
        sw, sh = SCREEN_W, SCREEN_H

        if self.current_track_idx < 0 or self.current_track_idx >= len(self.playing_list):
            return

        track = self.playing_list[self.current_track_idx]
        title = track.get('title', 'Unknown')
        artist = track.get('artist', '')
        album = track.get('album', '')

        # Album art area (left half)
        art_size = 80
        art_x = sx + 4
        art_y = sy + 24

        art = self._get_art(track)
        if art:
            c.create_image(art_x, art_y, anchor='nw', image=art, tags='screen')
        else:
            c.create_rectangle(art_x, art_y, art_x + art_size, art_y + art_size,
                               fill='#1A1A3A', outline='#333355', tags='screen')
            c.create_text(art_x + art_size // 2, art_y + art_size // 2,
                          text='♪', font=(FONT_EMOJI, 28), fill='#333366', tags='screen')

        # Track info (right of art)
        tx = art_x + art_size + 8
        tw = sw - art_size - 14
        c.create_text(tx, art_y + 4, text=title[:20], anchor='nw',
                      font=(FONT_UI, 8, 'bold'), fill='#FFFFFF', width=tw, tags='screen')
        c.create_text(tx, art_y + 18, text=artist[:22], anchor='nw',
                      font=(FONT_UI, 7), fill='#AAAAAA', width=tw, tags='screen')
        c.create_text(tx, art_y + 30, text=album[:22], anchor='nw',
                      font=(FONT_UI, 7), fill='#777777', width=tw, tags='screen')

        # ── Audiophile format badge ────────────────────────────────────────────
        ai = self.engine.audio_info
        codec = ai.codec_label or track.get('codec_label', track.get('format', ''))
        is_hires = ai.is_hires or track.get('is_hires', False)
        is_dsd = 'DSD' in codec.upper()
        is_ldac = track.get('ldac_compatible', False)
        rg = track.get('replaygain_track_db', 0.0)

        badge_x = tx
        badge_y = art_y + 44

        if is_dsd:
            badge_col, badge_fg = '#6B21A8', '#FFFFFF'
            badge_txt = 'DSD'
        elif is_hires:
            badge_col, badge_fg = '#B45309', '#FFFFFF'
            badge_txt = 'HI-RES'
        else:
            badge_col, badge_fg = '#1E3A5F', '#AAAACC'
            badge_txt = codec.split()[0][:6] if codec else 'PCM'

        bw = max(36, len(badge_txt) * 5 + 8)
        c.create_rectangle(badge_x, badge_y, badge_x + bw, badge_y + 12,
                           fill=badge_col, outline='', tags='screen')
        c.create_text(badge_x + bw // 2, badge_y + 6, text=badge_txt,
                      font=(FONT_UI, 6, 'bold'), fill=badge_fg, tags='screen')

        if is_ldac:
            lx = badge_x + bw + 4
            c.create_rectangle(lx, badge_y, lx + 32, badge_y + 12,
                               fill='#0D5C1F', outline='', tags='screen')
            c.create_text(lx + 16, badge_y + 6, text='LDAC✓',
                          font=(FONT_UI, 6, 'bold'), fill='#44FF88', tags='screen')

        if rg != 0.0:
            rg_x = badge_x + bw + (40 if is_ldac else 4)
            rg_label = f'RG{rg:+.1f}'
            c.create_text(rg_x, badge_y + 6, text=rg_label, anchor='w',
                          font=(FONT_UI, 6), fill='#888866', tags='screen')

        # Bit depth / sample rate line
        sr = ai.sample_rate or track.get('sample_rate', 44100)
        bd = ai.bit_depth or track.get('bit_depth', 16)
        sr_str = f'{sr // 1000}kHz' if sr >= 1000 else f'{sr}Hz'
        tech_line = f'{bd}bit / {sr_str}' if not is_dsd else 'DSD64/128'
        c.create_text(tx, badge_y + 16, text=tech_line, anchor='nw',
                      font=(FONT_MONO, 6), fill='#55AA55' if is_hires else '#555555', tags='screen')

        # Status icons
        state = '▶' if self.engine.is_playing else ('‖' if self.engine.is_paused else '■')
        rep = '⟳' if self.repeat else ''
        shuf = '⇄' if self.shuffle else ''
        c.create_text(tx, badge_y + 28,
                      text=f'{state}  {rep} {shuf}',
                      anchor='nw', font=(FONT_UI, 10), fill='#4499FF', tags='screen')

        # Progress bar
        bar_y = sy + art_y - sy + art_size + 14
        bar_x1 = sx + 8
        bar_x2 = sx + sw - 8
        bar_w = bar_x2 - bar_x1
        progress = (self._pos / self._dur) if self._dur > 0 else 0
        fill_w = int(bar_w * progress)

        c.create_rectangle(bar_x1, bar_y, bar_x2, bar_y + 5,
                           fill='#333333', outline='', tags='screen')
        if fill_w > 0:
            c.create_rectangle(bar_x1, bar_y, bar_x1 + fill_w, bar_y + 5,
                               fill='#2563EB', outline='', tags='screen')
        # thumb
        c.create_oval(bar_x1 + fill_w - 4, bar_y - 2,
                      bar_x1 + fill_w + 4, bar_y + 7,
                      fill='#FFFFFF', outline='', tags='screen')

        # Time stamps
        c.create_text(bar_x1, bar_y + 10, text=format_duration(self._pos),
                      anchor='nw', font=(FONT_MONO, 7), fill='#888888', tags='screen')
        c.create_text(bar_x2, bar_y + 10, text=format_duration(self._dur),
                      anchor='ne', font=(FONT_MONO, 7), fill='#888888', tags='screen')

        # Track number
        n = self.current_track_idx + 1
        total = len(self.playing_list)
        c.create_text(sx + sw // 2, bar_y + 10,
                      text=f'{n} of {total}', anchor='n',
                      font=(FONT_UI, 7), fill='#666666', tags='screen')

        # Vol bar
        vol_y = bar_y + 24
        vol_pct = self.engine.volume
        vol_w = int((sw - 40) * vol_pct)
        c.create_text(sx + 4, vol_y + 4, text='-', font=(FONT_MONO, 9, 'bold'),
                      fill='#666666', anchor='w', tags='screen')
        c.create_rectangle(sx + 16, vol_y + 1, sx + sw - 16, vol_y + 7,
                           fill='#1A1A1A', outline='#333333', tags='screen')
        if vol_w > 0:
            c.create_rectangle(sx + 16, vol_y + 1, sx + 16 + vol_w, vol_y + 7,
                               fill='#2255AA', outline='', tags='screen')
        c.create_text(sx + sw - 4, vol_y + 4, text='+', font=(FONT_MONO, 9, 'bold'),
                      fill='#666666', anchor='e', tags='screen')

    def _get_art(self, track: dict) -> ImageTk.PhotoImage | None:
        path = track.get('path', '')
        if path in self.album_art_cache:
            return self.album_art_cache[path]

        data = get_album_art(path)
        if not data:
            data = get_art_for_track(track.get('title', ''), track.get('artist', ''))

        if data:
            try:
                img = Image.open(io.BytesIO(data)).resize((80, 80), Image.LANCZOS)
                tk_img = ImageTk.PhotoImage(img)
                self.album_art_cache[path] = tk_img
                return tk_img
            except Exception:
                pass
        self.album_art_cache[path] = None
        return None

    # ── Album shelf (Cover Flow) ───────────────────────────────────────────────
    def _open_shelf(self, artist: str):
        artist_tracks = [t for t in self.library if t.get('artist') == artist]
        albums = sorted(
            {t['album'] for t in artist_tracks if t.get('album')},
            key=lambda a: (
                min((t.get('year') or '9999') for t in artist_tracks if t.get('album') == a),
                a.lower(),
            ),
        )
        self.shelf_artist = artist
        self.shelf_albums = albums
        self.shelf_idx = 0
        self._shelf_offset = 0.0
        self.shelf_mode = True
        self.now_playing_active = False
        # Preload art in background
        threading.Thread(target=self._preload_shelf_art, daemon=True).start()
        self._draw_screen()

    def _preload_shelf_art(self):
        artist_tracks = [t for t in self.library if t.get('artist') == self.shelf_artist]
        for album in self.shelf_albums:
            if album in self._shelf_art_cache:
                continue
            track = next((t for t in artist_tracks if t.get('album') == album), None)
            if not track:
                self._shelf_art_cache[album] = None
                continue
            data = get_album_art(track['path'])
            if not data:
                data = get_art_for_track(track.get('title', ''), track.get('artist', ''))
            if data:
                try:
                    from PIL import ImageEnhance
                    src = Image.open(io.BytesIO(data))
                    big = src.resize((96, 96), Image.LANCZOS)
                    sm  = src.resize((60, 60), Image.LANCZOS)
                    sm  = ImageEnhance.Brightness(sm).enhance(0.45)
                    self._shelf_art_cache[album] = (
                        ImageTk.PhotoImage(big),
                        ImageTk.PhotoImage(sm),
                    )
                except Exception:
                    self._shelf_art_cache[album] = None
            else:
                self._shelf_art_cache[album] = None
        self.root.after(0, self._draw_screen)

    def _draw_album_shelf(self):
        c = self.canvas
        sx, sy = SCREEN_X, SCREEN_Y
        sw, sh = SCREEN_W, SCREEN_H
        albums = self.shelf_albums
        idx = self.shelf_idx

        # All coords are absolute canvas coords, clamped inside screen rect
        cx = sx + sw // 2          # horizontal center of screen: 155
        TITLE_H  = 16
        DOTS_H   = 14
        LABEL_H  = 22
        ART_ZONE = sh - TITLE_H - DOTS_H - LABEL_H   # pixels available for art
        MAIN = min(96, ART_ZONE - 4)                  # main card size
        SIDE = int(MAIN * 0.62)                        # side card size (~60px)
        # Side cards overlap main by ~20px so they stay on screen
        SIDE_CX_OFF = MAIN // 2 + SIDE // 2 - 18      # center offset from screen-cx

        art_top = sy + TITLE_H + (ART_ZONE - MAIN) // 2   # vertically centered in art zone
        side_top = art_top + (MAIN - SIDE) // 2 + 8        # side cards slightly lower

        # ── Background ────────────────────────────────────────────────────────
        c.create_rectangle(sx, sy, sx + sw, sy + sh,
                           fill='#080808', outline='', tags='screen')

        # ── Title bar ─────────────────────────────────────────────────────────
        c.create_rectangle(sx, sy, sx + sw, sy + TITLE_H,
                           fill='#111111', outline='', tags='screen')
        c.create_text(cx, sy + TITLE_H // 2,
                      text=self.shelf_artist[:32],
                      font=(FONT_UI, 8, 'bold'), fill='#DDDDDD', tags='screen')

        if not albums:
            c.create_text(cx, sy + sh // 2, text='No albums',
                          font=(FONT_UI, 9), fill='#444444', tags='screen')
            return

        def _draw_card(album_name, left_x, top_y, size, is_main):
            art_pair = self._shelf_art_cache.get(album_name)
            if art_pair and isinstance(art_pair, tuple):
                img = art_pair[0] if is_main else art_pair[1]
                c.create_image(left_x, top_y, anchor='nw', image=img, tags='screen')
            else:
                # Placeholder box
                fill = '#0E0E1E' if is_main else '#0A0A16'
                c.create_rectangle(left_x, top_y, left_x + size, top_y + size,
                                   fill=fill, outline='#1A1A33' if is_main else '#111122',
                                   tags='screen')
                note_size = 28 if is_main else 16
                c.create_text(left_x + size // 2, top_y + size // 2,
                              text='♪', font=(FONT_EMOJI, note_size),
                              fill='#1A1A55' if is_main else '#111133', tags='screen')

        # ── Draw order: outer cards first, then side, then main on top ────────

        # Second neighbours (very small peek, only if they exist)
        for delta in (-2, 2):
            ni = idx + delta
            if 0 <= ni < len(albums):
                peek = int(SIDE * 0.72)
                px_off = SIDE_CX_OFF + SIDE // 2 + peek // 2 - 10
                px = cx + delta // abs(delta) * px_off - peek // 2
                py = side_top + (SIDE - peek) // 2 + 6
                # Only draw if px within screen
                if sx <= px and px + peek <= sx + sw:
                    _draw_card(albums[ni], px, py, peek, False)

        # Left neighbour
        if idx - 1 >= 0:
            lx = cx - SIDE_CX_OFF - SIDE // 2
            _draw_card(albums[idx - 1], lx, side_top, SIDE, False)

        # Right neighbour
        if idx + 1 < len(albums):
            rx = cx + SIDE_CX_OFF - SIDE // 2
            _draw_card(albums[idx + 1], rx, side_top, SIDE, False)

        # Main card shadow (drawn before main so it's behind)
        c.create_rectangle(cx - MAIN // 2 + 2, art_top + 2,
                           cx + MAIN // 2 + 2, art_top + MAIN + 2,
                           fill='#000000', outline='', tags='screen')

        # Main card — drawn last so it's on top of side cards
        _draw_card(albums[idx], cx - MAIN // 2, art_top, MAIN, True)

        # Thin reflection strip (darker rect below main)
        ref_h = min(18, sh - (art_top - sy) - MAIN - LABEL_H - DOTS_H - 2)
        if ref_h > 0:
            c.create_rectangle(cx - MAIN // 2, art_top + MAIN,
                               cx + MAIN // 2, art_top + MAIN + ref_h,
                               fill='#030308', outline='', tags='screen')

        # ── Album label + year ────────────────────────────────────────────────
        label_y = art_top + MAIN + ref_h + 2
        album = albums[idx]
        c.create_text(cx, label_y,
                      text=album[:34], anchor='n',
                      font=(FONT_UI, 8, 'bold'), fill='#EEEEEE', tags='screen')

        artist_tracks = [t for t in self.library
                         if t.get('artist') == self.shelf_artist and t.get('album') == album]
        year = next((t.get('year', '') for t in artist_tracks if t.get('year')), '')
        track_count = len(artist_tracks)
        sub = f"{year[:4]}  ·  {track_count} track{'s' if track_count != 1 else ''}"
        c.create_text(cx, label_y + 12, text=sub, anchor='n',
                      font=(FONT_UI, 6), fill='#555555', tags='screen')

        # ── Dot indicator ─────────────────────────────────────────────────────
        dots_y = sy + sh - 6
        dot_count = min(len(albums), 15)
        dot_start = max(0, min(idx - dot_count // 2, len(albums) - dot_count))
        for i in range(dot_count):
            ri = dot_start + i
            col = '#FFFFFF' if ri == idx else '#2A2A2A'
            dx2 = cx - (dot_count * 7) // 2 + i * 7
            r = 3 if ri == idx else 2
            c.create_oval(dx2 - r, dots_y - r, dx2 + r, dots_y + r,
                          fill=col, outline='', tags='screen')

    def _shelf_next(self):
        if self.shelf_idx < len(self.shelf_albums) - 1:
            self.shelf_idx += 1
            self._draw_screen()

    def _shelf_prev(self):
        if self.shelf_idx > 0:
            self.shelf_idx -= 1
            self._draw_screen()

    def _shelf_select(self):
        if not self.shelf_albums:
            return
        album = self.shelf_albums[self.shelf_idx]
        tracks = [t for t in self.library if t.get('artist') == self.shelf_artist
                  and t.get('album') == album]
        tracks.sort(key=lambda t: (t.get('track_num', 0), t.get('title', '').lower()))
        self.shelf_mode = False
        self._came_from_shelf = True   # back should return to shelf, not menu stack
        self._set_filtered(tracks)
        self._push_menu(album, tracks)

    # ── Navigation ─────────────────────────────────────────────────────────────
    def _navigate_down(self):
        items = self.current_menu_items
        if self.current_sel < len(items) - 1:
            self.current_sel += 1
            if self.current_sel >= self.scroll_offset + SCREEN_ROWS:
                self.scroll_offset += 1
        self._draw_screen()

    def _navigate_up(self):
        if self.current_sel > 0:
            self.current_sel -= 1
            if self.current_sel < self.scroll_offset:
                self.scroll_offset -= 1
        self._draw_screen()

    def _select(self):
        items = self.current_menu_items
        if not items or self.current_sel >= len(items):
            return

        item = items[self.current_sel]

        # Back item
        if isinstance(item, str) and item.startswith('↩'):
            self._go_back()
            return

        # Audio device selection
        if self.current_menu_title == 'Audio Output' and isinstance(item, str) and not item.startswith('↩'):
            self._select_audio_device(self.current_sel)
            return

        # Track item
        if isinstance(item, dict):
            self.playing_list = self.filtered
            self.current_track_idx = self.filtered.index(item) if item in self.filtered else self.current_sel
            self._play_current()
            return

        # Menu strings
        if item == 'Music':
            self._push_menu('Music', MUSIC_MENU)
        elif item == 'All Songs':
            self._set_filtered(self.library)
            self._push_menu('Songs', self.filtered)
        elif item == 'Artists':
            artists = sorted({t['artist'] for t in self.library if t.get('artist')})
            self._push_menu('Artists', artists)
        elif item == 'Albums':
            albums = sorted({t['album'] for t in self.library if t.get('album')})
            self._push_menu('Albums', albums)
        elif item == 'Now Playing':
            if self.current_track_idx >= 0:
                self.now_playing_active = True
                self._draw_screen()
        elif item == 'Add Folder':
            self._add_folder()
        elif item == 'Convert to MP3':
            self._convert_dialog()
        elif item == 'Settings':
            self._push_menu('Settings', [
                'Repeat: ' + ('On' if self.repeat else 'Off'),
                'Shuffle: ' + ('On' if self.shuffle else 'Off'),
                'Audio Output…',
                '↩ Back',
            ])
        elif item == 'Audio Output…':
            self._open_audio_output_menu()
        elif item.startswith('Repeat:'):
            self.repeat = not self.repeat
            self.current_menu_items[self.current_sel] = 'Repeat: ' + ('On' if self.repeat else 'Off')
            self._draw_screen()
        elif item.startswith('Shuffle:'):
            self.shuffle = not self.shuffle
            self.current_menu_items[self.current_sel] = 'Shuffle: ' + ('On' if self.shuffle else 'Off')
            self._draw_screen()
        else:
            # Artist → Cover Flow album shelf
            artist_tracks = [t for t in self.library if t.get('artist') == item]
            if artist_tracks:
                self._open_shelf(item)
                return

            # "★ All Songs" shortcut inside an artist menu
            if item == '★ All Songs':
                parent_artist = self.current_menu_title
                tracks = [t for t in self.library if t.get('artist') == parent_artist]
                tracks.sort(key=lambda t: (t.get('album', '').lower(), t.get('track_num', 0)))
                self._set_filtered(tracks)
                self._push_menu('All Songs', tracks)
                return

            # Album → Songs
            album_tracks = [t for t in self.library if t.get('album') == item]
            if album_tracks:
                album_tracks.sort(key=lambda t: (t.get('track_num', 0), t.get('title', '').lower()))
                self._set_filtered(album_tracks)
                self._push_menu(item, album_tracks)

    def _push_menu(self, title, items):
        self.menu_stack.append((self.current_menu_title, self.current_menu_items, self.current_sel))
        self.current_menu_title = title
        self.current_menu_items = list(items)
        self.current_sel = 0
        self.scroll_offset = 0
        self.now_playing_active = False
        self._draw_screen()

    def _go_back(self):
        if self.shelf_mode:
            self.shelf_mode = False
            self._draw_screen()
            return
        if self.now_playing_active:
            self.now_playing_active = False
            self._draw_screen()
            return
        # If we got here from the shelf, go back to the shelf
        if self._came_from_shelf:
            self._came_from_shelf = False
            self.menu_stack.pop()  # discard the album song-list entry
            self.shelf_mode = True
            self._draw_screen()
            return
        if self.menu_stack:
            title, items, sel = self.menu_stack.pop()
            self.current_menu_title = title
            self.current_menu_items = items
            self.current_sel = sel
            self.scroll_offset = max(0, sel - SCREEN_ROWS + 1)
        else:
            self.current_menu_title = 'Player G'
            self.current_menu_items = MAIN_MENU
            self.current_sel = 0
            self.scroll_offset = 0
        self._draw_screen()

    def _set_filtered(self, tracks):
        self.filtered = tracks

    # ── Playback ───────────────────────────────────────────────────────────────
    def _play_current(self):
        if self.current_track_idx < 0 or self.current_track_idx >= len(self.playing_list):
            return
        track = self.playing_list[self.current_track_idx]
        path = track.get('path', '')
        if not os.path.exists(path):
            return

        rg_db = track.get('replaygain_track_db', 0.0)

        def _load_and_play():
            try:
                self.engine.load(path, replaygain_db=rg_db)
                self.engine.play()
            except Exception as e:
                self.root.after(0, lambda: self._show_error(str(e)))
            self.root.after(0, self._draw_screen)

        threading.Thread(target=_load_and_play, daemon=True).start()
        self.now_playing_active = True
        self._draw_screen()

    def _show_error(self, msg: str):
        self._push_menu('Error', [msg[:40], '↩ Back'])

    def _on_track_end(self):
        self.root.after(100, self._advance_track)

    def _advance_track(self):
        if not self.playing_list:
            return
        if self.shuffle:
            import random
            self.current_track_idx = random.randint(0, len(self.playing_list) - 1)
        elif self.repeat:
            pass
        else:
            self.current_track_idx += 1
            if self.current_track_idx >= len(self.playing_list):
                self.current_track_idx = 0
        self._play_current()

    def _on_pos_update(self, pos, dur):
        self._pos = pos
        self._dur = dur
        if self.now_playing_active:
            self.root.after(0, self._draw_screen)

    # ── Wheel interaction ──────────────────────────────────────────────────────
    def _on_press(self, event):
        x, y = event.x, event.y

        # Track which region was pressed so drag knows what to do
        if (SCREEN_X <= x <= SCREEN_X + SCREEN_W and
                SCREEN_Y <= y <= SCREEN_Y + SCREEN_H):
            self._press_region = 'screen'
            self._handle_screen_click(x, y)
            return

        dist = math.hypot(x - WHEEL_CX, y - WHEEL_CY)

        if dist <= WHEEL_INNER_R:
            self._press_region = 'center'
            self._handle_center()
            return

        if dist <= WHEEL_R:
            self._press_region = 'wheel'
            angle_deg = math.degrees(math.atan2(y - WHEEL_CY, x - WHEEL_CX))
            self._wheel_scroll_angle = angle_deg
            self._scroll_accum = 0.0
            self._wheel_press_zone = angle_deg
            self._wheel_did_scroll = False
            return

        self._press_region = 'body'
        self._drag_x = x
        self._drag_y = y

    def _handle_screen_click(self, x, y):
        """Click directly on the screen — select row or scrub progress bar."""
        sx, sy = SCREEN_X, SCREEN_Y
        sw, sh = SCREEN_W, SCREEN_H
        cx = sx + sw // 2

        if self.shelf_mode:
            if x < cx - 40:
                self._shelf_prev()
            elif x > cx + 40:
                self._shelf_next()
            else:
                self._shelf_select()
            return

        if self.now_playing_active:
            # Progress bar scrub area — roughly the bar_y row
            art_y = sy + 24
            bar_y = art_y + 80 + 14
            if bar_y - 6 <= y <= bar_y + 14:
                bar_x1 = sx + 8
                bar_x2 = sx + sw - 8
                frac = max(0.0, min(1.0, (x - bar_x1) / (bar_x2 - bar_x1)))
                self.engine.seek(frac * self._dur)
                self._pos = frac * self._dur
                self._draw_screen()
            return

        # Menu click: figure out which row was tapped
        row_h = (sh - 22) // SCREEN_ROWS
        if y < sy + 22:
            return  # title bar
        row_idx = (y - sy - 22) // row_h
        abs_idx = self.scroll_offset + row_idx
        if abs_idx < len(self.current_menu_items):
            self.current_sel = abs_idx
            self._draw_screen()
            self.root.after(80, self._select)  # brief highlight then select

    def _on_drag_or_scroll(self, event):
        # Only wheel-scroll if the press started on the wheel ring
        if self._press_region == 'wheel' and self._wheel_scroll_angle is not None:
            dx = event.x - WHEEL_CX
            dy = event.y - WHEEL_CY
            new_angle = math.degrees(math.atan2(dy, dx))
            delta = new_angle - self._wheel_scroll_angle
            if delta > 180:
                delta -= 360
            elif delta < -180:
                delta += 360
            self._wheel_scroll_angle = new_angle
            self._scroll_accum += delta

            if self.shelf_mode:
                threshold = 22
                while self._scroll_accum >= threshold:
                    self._scroll_accum -= threshold
                    self._wheel_did_scroll = True
                    self._shelf_next()
                while self._scroll_accum <= -threshold:
                    self._scroll_accum += threshold
                    self._wheel_did_scroll = True
                    self._shelf_prev()
            elif self.now_playing_active:
                threshold = 12
                while self._scroll_accum >= threshold:
                    self._scroll_accum -= threshold
                    self._wheel_did_scroll = True
                    self.engine.set_volume(min(1.0, self.engine.volume + 0.03))
                    self._draw_screen()
                while self._scroll_accum <= -threshold:
                    self._scroll_accum += threshold
                    self._wheel_did_scroll = True
                    self.engine.set_volume(max(0.0, self.engine.volume - 0.03))
                    self._draw_screen()
            else:
                threshold = 18
                while self._scroll_accum >= threshold:
                    self._scroll_accum -= threshold
                    self._wheel_did_scroll = True
                    self._navigate_down()
                while self._scroll_accum <= -threshold:
                    self._scroll_accum += threshold
                    self._wheel_did_scroll = True
                    self._navigate_up()

        elif self._press_region == 'body':
            x = self.root.winfo_x() + event.x - self._drag_x
            y = self.root.winfo_y() + event.y - self._drag_y
            self.root.geometry(f'+{x}+{y}')
            self._drag_x = event.x
            self._drag_y = event.y




    def _on_release(self, event):
        if self._press_region == 'wheel' and self._wheel_press_zone is not None and not self._wheel_did_scroll:
            self._handle_wheel_zone(self._wheel_press_zone)
        self._wheel_scroll_angle = None
        self._scroll_accum = 0.0
        self._wheel_press_zone = None
        self._wheel_did_scroll = False
        self._press_region = 'body'

    def _handle_center(self):
        if self.shelf_mode:
            self._shelf_select()
        elif self.now_playing_active:
            self.engine.toggle_pause()
            self._draw_screen()
        else:
            self._select()

    def _handle_wheel_zone(self, angle_deg):
        # -45..45 = right, 45..135 = bottom, >=135 or <-135 = left, -45..-135 = top (menu)
        if self.shelf_mode:
            if -45 <= angle_deg < 45:
                self._shelf_next()
            elif angle_deg >= 135 or angle_deg < -135:
                self._shelf_prev()
            elif -135 <= angle_deg < -45:
                self._go_back()
            return

        if -45 <= angle_deg < 45:
            self._next_track()
        elif 45 <= angle_deg < 135:
            self.engine.toggle_pause()
            self._draw_screen()
        elif angle_deg >= 135 or angle_deg < -135:
            self._prev_track()
        else:
            self._go_back()

    def _next_track(self):
        if self.playing_list:
            self.current_track_idx = min(self.current_track_idx + 1, len(self.playing_list) - 1)
            self._play_current()

    def _prev_track(self):
        if self.playing_list:
            if self._pos > 3:
                self.engine.seek(0)
            else:
                self.current_track_idx = max(self.current_track_idx - 1, 0)
                self._play_current()

    # ── Keyboard ───────────────────────────────────────────────────────────────
    def _on_key(self, event):
        k = event.keysym
        if k in ('Down', 'j'):
            self._navigate_down()
        elif k in ('Up', 'k'):
            self._navigate_up()
        elif k in ('Return', 'space'):
            if self.now_playing_active:
                self.engine.toggle_pause()
                self._draw_screen()
            else:
                self._select()
        elif k in ('BackSpace', 'Escape'):
            self._go_back()
        elif k == 'Left':
            if self.shelf_mode:
                self._shelf_prev()
            else:
                self._go_back()
        elif k == 'Right':
            if self.shelf_mode:
                self._shelf_next()
            else:
                self._next_track()

    # ── Drag ──────────────────────────────────────────────────────────────────
    def _drag_start(self, event):
        # Only drag from body areas — not screen or wheel
        x, y = event.x, event.y
        on_screen = (SCREEN_X <= x <= SCREEN_X + SCREEN_W and SCREEN_Y <= y <= SCREEN_Y + SCREEN_H)
        on_wheel = math.hypot(x - WHEEL_CX, y - WHEEL_CY) <= WHEEL_R
        if on_screen or on_wheel:
            self._drag_x = -1
            return
        self._drag_x = x
        self._drag_y = y

    def _drag_motion(self, event):
        if self._drag_x < 0:
            return
        x = self.root.winfo_x() + event.x - self._drag_x
        y = self.root.winfo_y() + event.y - self._drag_y
        self.root.geometry(f'+{x}+{y}')

    # ── Context menu ───────────────────────────────────────────────────────────
    def _context_menu(self, event):
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label='Add Music Folder', command=self._add_folder)
        m.add_command(label='Convert to MP3…', command=self._convert_dialog)
        m.add_separator()
        m.add_command(label='Always on Top', command=self._toggle_topmost)
        m.add_separator()
        m.add_command(label='Quit Player G', command=self._close)
        m.tk_popup(event.x_root, event.y_root)

    def _minimize(self):
        self.root.overrideredirect(False)
        self.root.iconify()
        self.root.after(200, lambda: self.root.overrideredirect(True))

    def _toggle_topmost(self):
        current = self.root.attributes('-topmost')
        self.root.attributes('-topmost', not current)
        # Flash the green dot to confirm
        state = 'on top' if not current else 'normal'
        self.root.title(f'Player G — {state}')

    # ── Audio output ───────────────────────────────────────────────────────────
    def _open_audio_output_menu(self):
        import sounddevice as sd
        try:
            devices = sd.query_devices()
            output_devs = [
                (i, d['name']) for i, d in enumerate(devices)
                if d['max_output_channels'] > 0
            ]
        except Exception:
            output_devs = []

        current_idx = sd.default.device[1] if hasattr(sd.default.device, '__len__') else sd.default.device

        items = []
        for dev_id, name in output_devs:
            marker = '✓ ' if dev_id == current_idx else '  '
            items.append(f'{marker}{name[:34]}')
        items.append('↩ Back')

        self._audio_dev_ids = [d[0] for d in output_devs]
        self._push_menu('Audio Output', items)

    def _select_audio_device(self, list_idx: int):
        import sounddevice as sd
        if not hasattr(self, '_audio_dev_ids') or list_idx >= len(self._audio_dev_ids):
            return
        dev_id = self._audio_dev_ids[list_idx]
        sd.default.device = (sd.default.device[0] if hasattr(sd.default.device, '__len__') else None, dev_id)
        # Rebuild menu to show checkmark
        self._open_audio_output_menu()

    # ── Library ────────────────────────────────────────────────────────────────
    def _add_folder(self):
        folder = filedialog.askdirectory(title='Select Music Folder')
        if not folder:
            return

        def scan():
            def cb(i, total, name):
                self.root.after(0, lambda: self.root.title(f'Scanning {i}/{total}…'))
            new_tracks = scan_folder(folder, callback=cb)
            new_tracks = enrich_tracks(new_tracks)
            # Merge: keep existing tracks, add new ones not already in library
            existing_paths = {t['path'] for t in self.library}
            added = [t for t in new_tracks if t['path'] not in existing_paths]
            merged = self.library + added
            merged.sort(key=lambda t: (t['artist'].lower(), t['album'].lower(),
                                       t['track_num'], t['title'].lower()))
            self.library = merged
            self._set_filtered(self.library)
            save_library(merged, CACHE_PATH)
            self.root.after(0, self._after_scan)

        threading.Thread(target=scan, daemon=True).start()

    def _after_scan(self):
        self.root.title('Player G')
        self.current_menu_title = 'Player G'
        self.current_menu_items = MAIN_MENU
        self.current_sel = 0
        self.scroll_offset = 0
        self.menu_stack.clear()
        self._draw_screen()

    # ── Converter ─────────────────────────────────────────────────────────────
    def _convert_dialog(self):
        if not ffmpeg_available():
            messagebox.showwarning(
                'FFmpeg Required',
                'FFmpeg is not installed.\n\nDownload from https://ffmpeg.org/download.html\nand add to PATH.'
            )
            return

        files = filedialog.askopenfilenames(
            title='Select files to convert to MP3',
            filetypes=[('Audio files', '*.flac *.wav *.ogg *.aac *.m4a *.aiff *.aif *.wma *.opus *.dsf *.dff'), ('All files', '*.*')]
        )
        if not files:
            return

        out_dir = filedialog.askdirectory(title='Output folder (cancel = same as source)')

        total = len(files)
        done = [0]

        def on_done(success, msg):
            done[0] += 1
            if done[0] >= total:
                self.root.after(0, lambda: messagebox.showinfo('Done', f'Converted {total} file(s) to MP3.'))

        for f in files:
            convert_to_mp3(f, out_dir or None, bitrate='320k', done_cb=on_done)

    # ── Animation ──────────────────────────────────────────────────────────────
    def _animate(self):
        self._update_vol_bar()
        self.root.after(500, self._animate)

    def _update_vol_bar(self):
        c = self.canvas
        bar_x1 = SCREEN_X + 18
        bar_x2 = bar_x1 + int((SCREEN_W - 36) * self.engine.volume)
        bar_y1 = SCREEN_Y + SCREEN_H + 13
        bar_y2 = SCREEN_Y + SCREEN_H + 23
        c.coords(self._vol_bar, bar_x1, bar_y1, bar_x2, bar_y2)

    # ── Close ─────────────────────────────────────────────────────────────────
    def _close(self):
        self.engine.shutdown()
        self.root.destroy()


def main():
    # Hidden root keeps taskbar icon alive; actual UI is a Toplevel
    _root = tk.Tk()
    _root.withdraw()
    _root.title('Player G')

    root = tk.Toplevel(_root)
    root.title('Player G')
    root.configure(bg='#1A1A1A')
    root.overrideredirect(True)

    # Center window
    screen_w = root.winfo_screenwidth()
    screen_h = root.winfo_screenheight()
    x = (screen_w - W) // 2
    y = (screen_h - H) // 2
    root.geometry(f'{W}x{H}+{x}+{y}')
    root.resizable(False, False)

    # Show in taskbar via the hidden root
    root.attributes('-topmost', False)
    root.deiconify()

    app = PlayerG(root)

    def on_close():
        app.engine.shutdown()
        _root.destroy()

    root.protocol('WM_DELETE_WINDOW', on_close)
    _root.mainloop()


if __name__ == '__main__':
    main()
