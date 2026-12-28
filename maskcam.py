"""Виртуальная камера с масками.
Маски: PNG с прозрачным фоном в папке "masks" рядом с этим файлом.
Клавиши в окне предпросмотра: меню слева; N - следующая маска, +/- размер, W/S выше/ниже, Q - выход.
"""
from pathlib import Path
import sys
import cv2
import numpy as np
import pyvirtualcam
import shutil
import threading
from PIL import Image, ImageDraw, ImageFilter, ImageFont

# В EXE папка масок лежит рядом с самим EXE
BASE = Path(sys.executable if getattr(sys, "frozen", False) else __file__).parent
FOLDER = BASE / "masks"


def load_masks():
    FOLDER.mkdir(exist_ok=True)
    masks = [("Без маски", None)]
    for path in sorted(FOLDER.glob("*.png")):
        img = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_UNCHANGED)
        if img is not None and img.dtype == np.uint8 and img.ndim == 3 and img.shape[2] == 4:
            masks.append((path.stem, img))
        else:
            print("Пропускаю (нужен PNG с прозрачным фоном):", path.name)
    return masks


def overlay(frame, mask, cx, cy, width):
    height = int(width * mask.shape[0] / mask.shape[1])
    if width < 2 or height < 2:
        return
    m = cv2.resize(mask, (width, height))
    x, y = cx - width // 2, cy - height // 2
    x1, y1 = max(x, 0), max(y, 0)
    x2, y2 = min(x + width, frame.shape[1]), min(y + height, frame.shape[0])
    if x1 >= x2 or y1 >= y2:
        return
    part = m[y1 - y:y2 - y, x1 - x:x2 - x]
    alpha = part[:, :, 3:] / 255.0
    roi = frame[y1:y2, x1:x2]
    roi[:] = (part[:, :, :3] * alpha + roi * (1 - alpha)).astype(np.uint8)


TABS = [("masks", "Маски"), ("settings", "Настройки"), ("camera", "Камера")]


def get_font(size):
    for name in ("segoeui.ttf", "DejaVuSans.ttf", "Arial Unicode.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default()


def glass(img, box, radius=27, tint=0.22):
    """Матовое стекло: размытый фон, белый оттенок и светлая кромка."""
    w, h = box[2] - box[0], box[3] - box[1]
    part = img.crop(box).filter(ImageFilter.GaussianBlur(14))
    part = Image.blend(part, Image.new("RGB", (w, h), "white"), tint)
    shape = Image.new("L", (w, h), 0)
    ImageDraw.Draw(shape).rounded_rectangle((0, 0, w - 1, h - 1), radius, fill=255)
    img.paste(part, box[:2], shape)
    ImageDraw.Draw(img).rounded_rectangle(box, radius, outline=(235, 240, 255), width=1)


def items(tab, masks, page):
    if tab == "masks":
        first = page * 5
        rows = [(("mask", i), masks[i][0][:14]) for i in range(first, min(first + 5, len(masks)))]
        if len(masks) > 5:
            rows.append(("page", "Ещё маски"))
        return rows + [("add", "+ Добавить")]
    if tab == "settings":
        return [("plus", "Крупнее"), ("minus", "Мельче"), ("up", "Выше"), ("down", "Ниже")]
    return [("switch", "Другая камера"), ("mirror", "Зеркало"), ("quit", "Выход")]


def draw_ui(frame, font, tab, masks, current, page):
    img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
    hits = {}

    def button(key, label, box, active):
        glass(img, box, 18, 0.5 if active else 0.2)
        ImageDraw.Draw(img).text(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), label, font=font,
                                 fill="white", anchor="mm", stroke_width=1, stroke_fill=(30, 30, 60))
        hits[key] = box

    glass(img, (12, 12, 180, img.height - 12), 30, 0.12)
    for n, (key, label) in enumerate(TABS):
        button(("tab", key), label, (22, 24 + n * 62, 170, 76 + n * 62), key == tab)
    rows = items(tab, masks, page) if tab else []
    if rows:
        glass(img, (192, 12, 404, 24 + len(rows) * 58), 30, 0.12)
        for n, (key, label) in enumerate(rows):
            button(key, label, (202, 22 + n * 58, 394, 72 + n * 58), key == ("mask", current))
    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR), hits


def pick_mask():
    from tkinter import Tk, filedialog
    root = Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    path = filedialog.askopenfilename(filetypes=[("PNG", "*.png")])
    root.destroy()
    if path:
        shutil.copy(path, FOLDER / Path(path).name)
    return bool(path)


class Phone:
    """Читает видео с айфона и хранит только свежий кадр, чтобы не копилась задержка."""

    def __init__(self, ip):
        self.cap = cv2.VideoCapture(f"http://{ip}:8080")
        self.ok, self.frame = self.cap.read()
        self.new = threading.Event()
        self.new.set()
        self.running = True
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.thread.start()

    def loop(self):
        while self.running and self.ok:
            self.ok, frame = self.cap.read()
            if self.ok:
                self.frame = frame
            self.new.set()

    def read(self):
        if not self.new.wait(5):
            return False, None
        self.new.clear()
        return self.ok, self.frame.copy() if self.ok else None

    def release(self):
        self.running = False
        self.thread.join(1)
        self.cap.release()


def main():
    ip = input("IP айфона (или просто Enter для веб-камеры): ").strip()
    cam = Phone(ip) if ip else cv2.VideoCapture(0)
    if not ip:
        cam.set(cv2.CAP_PROP_FRAME_WIDTH, 960)
        cam.set(cv2.CAP_PROP_FRAME_HEIGHT, 540)
    ok, frame = cam.read()
    if not ok:
        sys.exit("Камера не найдена или занята другой программой.")
    h, w = frame.shape[:2]
    finder = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    masks = load_masks()
    current, scale, shift = 0 if ip else min(1, len(masks) - 1), 1.3, 0.0
    faces, count = [], 0
    font, hits, clicked = get_font(22), {}, []
    tab, page, index, mirror = "masks", 0, 0, True

    def on_mouse(event, x, y, *_):
        if event == cv2.EVENT_LBUTTONUP:
            clicked.extend(k for k, b in hits.items() if b[0] <= x <= b[2] and b[1] <= y <= b[3])

    cv2.namedWindow("MaskCam")
    cv2.setMouseCallback("MaskCam", on_mouse)

    with pyvirtualcam.Camera(w, h, 30, fmt=pyvirtualcam.PixelFormat.BGR) as out:
        print("Виртуальная камера:", out.device)
        while True:
            ok, frame = cam.read()
            if not ok:
                break
            frame = cv2.resize(frame, (w, h))
            if count % 3 == 0:  # ищем лицо не в каждом кадре, чтобы не грузить компьютер
                gray = cv2.cvtColor(cv2.resize(frame, None, fx=0.5, fy=0.5), cv2.COLOR_BGR2GRAY)
                faces = finder.detectMultiScale(gray, 1.2, 5, minSize=(40, 40))
            count += 1
            if masks[current][1] is not None:
                for (x, y, fw, fh) in faces:
                    overlay(frame, masks[current][1], int((x + fw / 2) * 2),
                            int((y + fh / 2 + fh * shift) * 2), int(fw * 2 * scale))
            out.send(frame)
            preview = cv2.flip(frame, 1) if mirror else frame.copy()
            view, hits = draw_ui(preview, font, tab, masks, current, page)  # меню видите только вы
            cv2.imshow("MaskCam", view)
            key = cv2.waitKey(1) & 0xFF
            keys = {ord("n"): "next", ord("+"): "plus", ord("="): "plus", ord("-"): "minus",
                    ord("w"): "up", ord("s"): "down", ord("q"): "quit"}
            action = clicked.pop(0) if clicked else keys.get(key)
            if action == "quit" or cv2.getWindowProperty("MaskCam", cv2.WND_PROP_VISIBLE) < 1:
                break
            if isinstance(action, tuple):
                if action[0] == "tab":
                    tab = None if tab == action[1] else action[1]
                else:
                    current = action[1]
            elif action == "next":
                current = (current + 1) % len(masks)
            elif action == "page":
                page = (page + 1) % ((len(masks) + 4) // 5)
            elif action == "mirror":
                mirror = not mirror
            elif action == "switch":
                cam.release()
                for step in range(1, 5):
                    cam = cv2.VideoCapture((index + step) % 4)
                    if cam.read()[0]:
                        index = (index + step) % 4
                        break
                    cam.release()
            elif action == "plus":
                scale += 0.1
            elif action == "minus":
                scale = max(0.3, scale - 0.1)
            elif action == "up":
                shift -= 0.05
            elif action == "down":
                shift += 0.05
            elif action == "add" and pick_mask():
                masks = load_masks()
                current = len(masks) - 1
                page = current // 5
            out.sleep_until_next_frame()
    cam.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    try:
        main()
    except BaseException as error:  # чтобы окно не закрылось раньше, чем прочитаете ошибку
        print("Ошибка:", error)
        input("Нажмите Enter, чтобы закрыть...")
