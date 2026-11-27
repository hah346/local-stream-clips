"""Windows controls for the local clip factory."""
import ctypes
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import font

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps, ImageTk

import local_control as control

W, H = 960, 580
INK, MUTED, MINT, PINK = '#fff7fc', '#ead4e2', '#9af8d4', '#ffb1cb'
ROOT = Path(__file__).resolve().parent
CARD = (234, 91, 726, 485)


def scene_image():
    backdrop = ROOT / 'panel_assets' / 'sunset.png'
    if backdrop.is_file():
        with Image.open(backdrop) as source:
            scene = ImageOps.fit(source.convert('RGB'), (W, H), centering=(.71, .5))
    else:
        y, x = np.mgrid[:H, :W]
        glow = np.exp(-(((x - W * .73) / 430) ** 2 + ((y - H * .54) / 220) ** 2))
        scene = Image.fromarray((np.array([23, 11, 37]) + glow[..., None] * [168, 49, 83]).astype(np.uint8))
    vignette = Image.new('RGBA', (W, H))
    draw = ImageDraw.Draw(vignette)
    for y in range(H):
        draw.line((0, y, W, y), fill=(17, 7, 25, round(17 + 77 * (abs(y - H / 2) / (H / 2)) ** 3)))
    return Image.alpha_composite(scene.convert('RGBA'), vignette)


def glass(scene, box, radius, *, blur, tint, gleam=0):
    """Sample the scene through a blurred lens with a curved rim."""
    left, top, right, bottom = box
    width, height = right - left, bottom - top
    y, x = np.mgrid[:height, :width].astype(np.float32)
    cx, cy = (width - 1) / 2, (height - 1) / 2
    dx = np.abs(x - cx) - (cx - radius)
    dy = np.abs(y - cy) - (cy - radius)
    edge = radius - (np.hypot(dx.clip(0), dy.clip(0)) + np.minimum(np.maximum(dx, dy), 0))
    bend = np.exp(-abs(edge - 3) / 7)
    sx = (left + x + (x - cx) / cx * bend * 15).round().astype(int).clip(0, W - 1)
    sy = (top + y + (y - cy) / cy * bend * 13).round().astype(int).clip(0, H - 1)
    clear = np.asarray(scene.convert('RGB'))[sy, sx].astype(np.float32)
    soft = np.asarray(scene.filter(ImageFilter.GaussianBlur(blur)).convert('RGB'))[sy, sx]
    refracted = (.74 * bend)[..., None]
    rgb = soft * (1 - refracted) + clear * refracted
    strength = (tint[3] + 0.10 * np.sin(y / height * np.pi))[..., None]
    rgb = rgb * (1 - strength) + np.array(tint[:3]) * strength

    upper = np.clip(1 - y / (height * .63), 0, 1)
    rim = np.exp(-abs(edge - .85) / 1.65)
    highlight = rim * (.16 + .44 * upper + .15 * x / width)
    highlight += (.08 + gleam * .18) * upper ** 2
    highlight += bend * (.025 + gleam * .09)
    rgb += (np.array([255, 226, 247]) - rgb) * highlight.clip(0, .9)[..., None]
    alpha = (edge + .6).clip(0, 1) * 255
    return Image.fromarray(np.dstack((rgb.clip(0, 255), alpha)).astype(np.uint8))


def dark_title_bar(window):
    window.update_idletasks()
    user32 = ctypes.windll.user32
    user32.GetParent.restype = ctypes.c_void_p
    hwnd = ctypes.c_void_p(user32.GetParent(ctypes.c_void_p(window.winfo_id())))
    for attribute, value in ((20, 1), (35, 0x241322), (36, 0xF8E9F5)):
        setting = ctypes.c_int(value)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(setting), ctypes.sizeof(setting))


class Panel:
    def __init__(self, window):
        self.window = window
        window.title('Local Stream Clips')
        icon = ROOT / 'panel_assets' / 'panel.ico'
        if icon.is_file():
            window.iconbitmap(str(icon))
        window.geometry(f'{W}x{H}')
        window.resizable(False, False)
        self.canvas = tk.Canvas(window, width=W, height=H, highlightthickness=0, bg='#271127', takefocus=True)
        self.canvas.pack(fill='both', expand=True)
        dark_title_bar(window)

        families = set(font.families(window))
        self.body_font = next((name for name in ('SF Pro Text', 'SF Pro', 'Segoe UI Variable Text') if name in families), 'Segoe UI')
        self.title_font = next((name for name in ('SF Pro Display', 'SF Pro', 'Segoe UI Variable Display') if name in families), self.body_font)
        self.images = []
        self.scene = scene_image()
        shadow = Image.new('RGBA', (W, H))
        ImageDraw.Draw(shadow).rounded_rectangle((235, 103, 725, 504), radius=40, fill=(12, 4, 19, 150))
        self.backdrop = Image.alpha_composite(self.scene, shadow.filter(ImageFilter.GaussianBlur(25)))
        self.place_image(0, 0, self.backdrop)
        surface = glass(self.scene, CARD, 40, blur=22, tint=(37, 15, 42, .51))
        self.place_image(CARD[0], CARD[1], surface)
        self.button_scene = self.backdrop.copy()
        self.button_scene.alpha_composite(surface, dest=CARD[:2])

        self.results = queue.Queue()
        self.busy = False
        self.reading = False
        self.current = ('unknown', False, False)
        self.buttons = {}
        self.hovered = self.focused = self.pressed = None

        self.label(480, 150, 'Local Stream Clips', 37, bold=True, family=self.title_font)
        self.label(480, 193, 'Stream capture, highlights, and TikTok', 15, MUTED)
        self.canvas.create_line(275, 222, 685, 222, fill='#89647e')
        self.dot = self.canvas.create_oval(277, 251, 287, 261, fill=PINK, outline='')
        self.state_label = self.label(302, 256, '', 19, bold=True, anchor='w')
        self.publish_label = self.label(302, 283, '', 13, MUTED, anchor='w')

        self.add_button('on', 'Start', (274, 314, 474, 369), control.turn_on, (76, 46, 59, .30))
        self.add_button('off', 'Stop', (486, 314, 686, 369), control.turn_off, (52, 29, 59, .34))
        self.add_button('publish', '', (274, 381, 686, 436), self.toggle_publication, (50, 34, 66, .32))
        self.note = self.label(480, 459, '', 11, MUTED, width=405)

        self.canvas.bind('<Motion>', self.pointer)
        self.canvas.bind('<Leave>', lambda _: self.set_hover(None))
        self.canvas.bind('<ButtonPress-1>', self.press)
        self.canvas.bind('<ButtonRelease-1>', self.release)
        self.canvas.bind('<Tab>', lambda _: self.move_focus(1))
        self.canvas.bind('<Shift-Tab>', lambda _: self.move_focus(-1))
        self.canvas.bind('<Return>', self.activate_focused)
        self.canvas.bind('<space>', self.activate_focused)
        self.canvas.bind('<FocusOut>', lambda _: self.set_focus(None))
        window.after(60, self.poll)
        window.after(70, self.handle_results)
        self.display()

    def label(self, x, y, value, size, color=INK, *, bold=False, family=None, **options):
        return self.canvas.create_text(x, y, text=value, fill=color,
                                       font=(family or self.body_font, -size, 'bold' if bold else 'normal'), **options)

    def place_image(self, x, y, image):
        photo = ImageTk.PhotoImage(image, master=self.window)
        self.images.append(photo)
        return self.canvas.create_image(x, y, anchor='nw', image=photo)

    def add_button(self, key, caption, box, callback, tint):
        left, top, right, bottom = box
        base = glass(self.button_scene, box, 27, blur=5, tint=tint)
        lit = glass(self.button_scene, box, 27, blur=5, tint=tint, gleam=1)
        inactive = Image.blend(base, glass(self.button_scene, box, 27, blur=5, tint=(38, 23, 45, .65)), .75)
        photos = [ImageTk.PhotoImage(Image.blend(base, lit, step / 6), master=self.window) for step in range(7)]
        disabled = ImageTk.PhotoImage(inactive, master=self.window)
        image = self.canvas.create_image(left, top, anchor='nw', image=photos[0])
        x, y = (left + right) / 2, (top + bottom) / 2
        text = self.label(x + 10, y, caption, 15, bold=True)
        bounds = self.canvas.bbox(text)
        icon_x = (bounds[0] if bounds else x) - 14
        icon = self.canvas.create_text(icon_x, y, text={'on': '▶', 'off': '■', 'publish': 'Ⅱ'}[key],
                                       fill=INK, font=('Segoe UI Symbol', -13))
        self.buttons[key] = dict(box=box, callback=callback, photos=photos, disabled=disabled,
                                 image=image, text=text, icon=icon, enabled=True, level=0, timer=None)

    def hit(self, x, y):
        for key, item in self.buttons.items():
            left, top, right, bottom = item['box']
            cy = (top + bottom) / 2
            radius = (bottom - top) / 2
            cx = min(max(x, left + radius), right - radius)
            if item['enabled'] and (x - cx) ** 2 + (y - cy) ** 2 <= radius ** 2:
                return key
        return None

    def refresh_button(self, key):
        item = self.buttons[key]
        active = item['enabled']
        target = (3 if key == self.pressed else 6) if key in (self.hovered, self.focused) else 0
        if not active:
            target = 0
        if item['timer'] is not None:
            self.window.after_cancel(item['timer'])
            item['timer'] = None

        def frame():
            level = item['level']
            level += (target > level) - (target < level)
            item['level'] = level
            self.canvas.itemconfigure(item['image'], image=item['photos'][level] if active else item['disabled'])
            if level != target:
                item['timer'] = self.window.after(16, frame)
            else:
                item['timer'] = None

        color = INK if active else '#d1b7cb'
        self.canvas.itemconfigure(item['text'], fill=color)
        self.canvas.itemconfigure(item['icon'], fill=color)
        frame()

    def set_hover(self, key):
        previous, self.hovered = self.hovered, key
        self.canvas.configure(cursor='hand2' if key else '')
        if key != previous:
            for changed in (previous, key):
                if changed:
                    self.refresh_button(changed)

    def set_focus(self, key):
        previous, self.focused = self.focused, key
        if key != previous:
            for changed in (previous, key):
                if changed:
                    self.refresh_button(changed)

    def pointer(self, event):
        self.set_hover(self.hit(event.x, event.y))

    def press(self, event):
        self.canvas.focus_set()
        self.pressed = self.hit(event.x, event.y)
        self.set_focus(None)
        if self.pressed:
            self.refresh_button(self.pressed)

    def release(self, event):
        key, self.pressed = self.pressed, None
        if key:
            self.refresh_button(key)
            if key == self.hit(event.x, event.y):
                self.run(self.buttons[key]['callback'])

    def move_focus(self, step):
        keys = [key for key, item in self.buttons.items() if item['enabled']]
        if keys:
            index = keys.index(self.focused) if self.focused in keys else (-1 if step > 0 else 0)
            self.set_focus(keys[(index + step) % len(keys)])
        return 'break'

    def activate_focused(self, _event):
        if self.focused and self.buttons[self.focused]['enabled']:
            self.run(self.buttons[self.focused]['callback'])
        return 'break'

    def dispatch(self,operation,interactive):
        def work():
            try:
                self.results.put((interactive,operation(),None))
            except Exception as error:
                text=str(error) if isinstance(error,RuntimeError) else 'Could not refresh the status. Try again.'
                self.results.put((interactive,None,text))
        threading.Thread(target=work,daemon=True).start()

    def run(self,operation):
        if self.busy:
            return
        self.busy=True
        self.canvas.itemconfigure(self.note,text='Working…')
        self.display()
        self.dispatch(operation,True)

    def poll(self):
        if not self.reading and not self.busy:
            self.reading=True
            self.dispatch(control.status,False)
        self.window.after(5000,self.poll)

    def handle_results(self):
        try:
            while True:
                interactive,current,error=self.results.get_nowait()
                if interactive:
                    self.busy=False
                    self.canvas.itemconfigure(self.note,text=error or '')
                else:
                    self.reading=False
                if not self.busy:
                    if current is not None:
                        self.current=current
                    elif not interactive and self.current[0]=='unknown':
                        self.canvas.itemconfigure(self.note,text=error)
                    self.display()
        except queue.Empty:
            pass
        self.window.after(70,self.handle_results)

    def toggle_publication(self):
        return control.pause_or_resume_publication(not self.current[1])


    def display(self):
        state, publication, blocked = self.current
        title = {'running': 'Clip factory is running', 'disabled': 'Clip factory is off',
                 'ready': 'Clip factory is ready', 'unknown': 'Checking status'}.get(state, 'Status unavailable')
        self.canvas.itemconfigure(self.state_label, text=title)
        self.canvas.itemconfigure(self.dot, fill=MINT if state == 'running' else PINK)
        if state == 'unknown':
            label = ''
        elif state == 'disabled':
            label = 'Windows auto-start is disabled'
        elif blocked:
            label = 'Verify the last post in TikTok Studio'
        else:
            label = 'Auto-posting is on' if publication else 'Auto-posting is paused'
        self.canvas.itemconfigure(self.publish_label, text=label)
        publish = self.buttons['publish']
        self.canvas.itemconfigure(publish['text'], text='Pause auto-posting' if publication else 'Resume auto-posting')
        text_left, _, _, _ = self.canvas.bbox(publish['text'])
        _, icon_y = self.canvas.coords(publish['icon'])
        self.canvas.coords(publish['icon'], text_left - 14, icon_y)
        self.canvas.itemconfigure(publish['icon'], text='Ⅱ' if publication else '▶')
        for key, available in (('on', state != 'running'), ('off', state != 'disabled'), ('publish', state != 'unknown')):
            self.buttons[key]['enabled'] = available and not self.busy
            self.refresh_button(key)
        if self.focused and not self.buttons[self.focused]['enabled']:
            self.set_focus(None)
        if self.hovered and not self.buttons[self.hovered]['enabled']:
            self.set_hover(None)


if __name__ == '__main__':
    ctypes.windll.user32.SetProcessDPIAware()
    app = tk.Tk()
    Panel(app)
    app.mainloop()
