
import math
import re
import subprocess
from pathlib import Path

import imageio_ffmpeg


FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()

WIDTH = 1080
HEIGHT = 1920
TOP_HEIGHT = 1152
BOTTOM_HEIGHT = 768
FPS = 30
MAX_SEGMENTS = 500


def get_duration(path):
    result = subprocess.run(
        [FFMPEG, "-hide_banner", "-i", str(path), "-f", "null", "-"],
        capture_output=True,
        text=True
    )

    match = re.search(
        r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)",
        result.stderr
    )

    if not match:
        raise RuntimeError(
            f"Не удалось определить длительность файла: {path}"
        )

    hours = int(match.group(1))
    minutes = int(match.group(2))
    seconds = float(match.group(3))

    return hours * 3600 + minutes * 60 + seconds


def render_video(
    original_path: str,
    animation_paths: list[str],
    output_path: str
):
    original = Path(original_path)
    output = Path(output_path)

    if not original.exists():
        raise FileNotFoundError("Исходное видео не найдено")

    if not animation_paths:
        raise ValueError("Не выбраны анимации")

    animations = [Path(path) for path in animation_paths]

    for animation in animations:
        if not animation.exists():
            raise FileNotFoundError(
                f"Анимация не найдена: {animation}"
            )

    original_duration = get_duration(original)

    animation_durations = [
        get_duration(animation)
        for animation in animations
    ]

    cycle_duration = sum(animation_durations)

    if cycle_duration <= 0:
        raise RuntimeError("Некорректная длительность анимаций")

    # Считаем, сколько раз нужно повторить весь выбранный список.
    cycles = math.ceil(original_duration / cycle_duration) + 1

    sequence = animations * cycles

    if len(sequence) > MAX_SEGMENTS:
        raise RuntimeError(
            "Слишком длинная последовательность анимаций"
        )

    command = [FFMPEG, "-hide_banner", "-y", "-i", str(original)]

    # Каждая анимация добавляется отдельно и в правильном порядке.
    for animation in sequence:
        command += ["-i", str(animation)]

    filters = []

    # Верхняя часть: размытый фон и исходное видео целиком.
    filters.append(
        "[0:v]split=2[bgsrc][fgsrc];"
        "[bgsrc]"
        "scale=1080:1152:force_original_aspect_ratio=increase,"
        "crop=1080:1152,"
        "boxblur=18:8[bg];"
        "[fgsrc]"
        "scale=1080:1152:force_original_aspect_ratio=decrease,"
        "setsar=1[fg];"
        "[bg][fg]"
        "overlay=(W-w)/2:(H-h)/2,"
        "fps=30,setsar=1[top]"
    )

    # Нормализуем каждую анимацию.
    animation_labels = []

    for index, animation in enumerate(sequence):
        input_index = index + 1
        label = f"a{index}"

        filters.append(
            f"[{input_index}:v]"
            "setpts=PTS-STARTPTS,"
            "scale=1080:768:force_original_aspect_ratio=increase,"
            "crop=1080:768,"
            "setsar=1,"
            "fps=30,"
            "format=yuv420p"
            f"[{label}]"
        )

        animation_labels.append(f"[{label}]")

    # Склеиваем все анимации в одну последовательность.
    filters.append(
        "".join(animation_labels)
        + f"concat=n={len(sequence)}:v=1:a=0,"
        "setpts=PTS-STARTPTS,"
        f"trim=duration={original_duration},"
        "setpts=PTS-STARTPTS[bottom]"
    )

    # Соединяем верхние 60% и нижние 40%.
    filters.append(
        "[top][bottom]"
        "vstack=inputs=2,"
        "format=yuv420p[outv]"
    )

    command += [
        "-filter_complex", ";".join(filters),
        "-map", "[outv]",
        "-map", "0:a?",
        "-t", str(original_duration),
        "-c:v", "libx264",
        "-preset", "ultrafast",
        "-crf", "23",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "128k",
        "-ar", "44100",
        "-movflags", "+faststart",
        str(output)
    ]

    result = subprocess.run(
        command,
        capture_output=True,
        text=True
    )

    if result.returncode != 0:
        raise RuntimeError(
            "Ошибка сборки видео:\n" + result.stderr[-3000:]
        )

    if not output.exists() or output.stat().st_size == 0:
        raise RuntimeError("Готовое видео не создано")

    return str(output)
