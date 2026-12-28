
import subprocess
import imageio_ffmpeg
from pathlib import Path


FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()


def render_video(
    original_path: str,
    animation_paths: list[str],
    output_path: str
):
    if not animation_paths:
        raise ValueError("Не выбраны анимации")

    original = Path(original_path)
    output = Path(output_path)

    if not original.exists():
        raise FileNotFoundError("Исходное видео не найдено")

    for path in animation_paths:
        if not Path(path).exists():
            raise FileNotFoundError(f"Анимация не найдена: {path}")

    # Получаем длительность оригинального видео.
    probe = subprocess.run(
        [
            FFMPEG,
            "-i", str(original),
            "-f", "null",
            "-"
        ],
        capture_output=True,
        text=True
    )

    import re
    match = re.search(
        r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)",
        probe.stderr
    )

    if not match:
        raise RuntimeError("Не удалось определить длительность видео")

    duration = (
        int(match.group(1)) * 3600
        + int(match.group(2)) * 60
        + float(match.group(3))
    )

    # Повторяем выбранные анимации по кругу.
    inputs = ["-i", str(original)]

    for path in animation_paths:
        inputs += ["-stream_loop", "-1", "-i", str(path)]

    filters = []

    # Верхняя часть: исходное видео, целиком и пропорционально.
    filters.append(
        "[0:v]scale=1080:1166:force_original_aspect_ratio=decrease,"
        "pad=1080:1166:(ow-iw)/2:(oh-ih)/2:black,"
        "setsar=1,fps=30[top]"
    )

    # Нижняя часть: анимации.
    animation_labels = []

    for index in range(len(animation_paths)):
        source_index = index + 1
        label = f"anim{index}"

        filters.append(
            f"[{source_index}:v]"
            "scale=1080:754:force_original_aspect_ratio=increase,"
            "crop=1080:754,setsar=1,fps=30,"
            f"setpts=PTS-STARTPTS[{label}]"
        )

        animation_labels.append(f"[{label}]")

    # Объединяем анимации последовательно.
    filters.append(
        "".join(animation_labels)
        + f"concat=n={len(animation_paths)}:v=1:a=0,"
        "setpts=PTS-STARTPTS,"
        f"trim=duration={duration},setpts=PTS-STARTPTS[bottom]"
    )

    # Соединяем верх и низ.
    filters.append(
        "[top][bottom]vstack=inputs=2,"
        "format=yuv420p[out]"
    )

    command = [
        FFMPEG,
        *inputs,
        "-filter_complex", ";".join(filters),
        "-map", "[out]",
        "-map", "0:a?",
        "-t", str(duration),
        "-c:v", "libx264",
        "-preset", "ultrafast",
        "-crf", "23",
        "-c:a", "aac",
        "-b:a", "128k",
        "-movflags", "+faststart",
        "-y",
        str(output)
    ]

    result = subprocess.run(
        command,
        capture_output=True,
        text=True
    )

    if result.returncode != 0:
        raise RuntimeError(result.stderr[-3000:])

    return str(output)
