import re
import subprocess
from pathlib import Path


def find_usb_stereo_device(config: dict) -> str | None:
    width = int(config.get('launch_width', config['width']))
    height = int(config.get('launch_height', config['height']))
    device = str(config.get('video_device', 'auto'))
    candidates = [Path(device)] if device != 'auto' else sorted(
        Path('/dev/v4l/by-id').glob('*-video-index0')
    )
    if not candidates and device == 'auto':
        candidates = sorted(Path('/dev').glob('video*'))
    for candidate in candidates:
        try:
            result = subprocess.run(
                ['v4l2-ctl', '-d', str(candidate), '--list-formats-ext'],
                capture_output=True, text=True, timeout=2, check=False,
            )
        except subprocess.TimeoutExpired:
            continue
        mjpeg = False
        for line in result.stdout.splitlines():
            if re.search(r"\[\d+\]:\s*'", line):
                mjpeg = "'MJPG'" in line
            if mjpeg and re.search(rf'\b{width}\s*x\s*{height}\b', line):
                return str(candidate)
    return None


def select_head_camera(head: dict, stereo: dict, mode: str) -> tuple[dict, str]:
    if mode in {'auto', 'usb_stereo'}:
        try:
            device = find_usb_stereo_device(stereo)
        except FileNotFoundError:
            if mode == 'usb_stereo':
                raise ValueError('USB 双目识别需要 v4l2-ctl，请先安装 v4l-utils。') from None
            device = None
        if device:
            return {
                **stereo, 'video_device': device,
                'stereo_eye': 'left',
                'stereo_swap_eyes': bool(stereo.get('stereo_swap_eyes', True)),
                'width': 960, 'height': 540,
            }, f'USB 双目（{device}）；采集左眼 960×540，VR 保留双目'
        if mode == 'usb_stereo':
            raise ValueError('未检测到支持双目模板分辨率的 MJPEG 相机，请检查 USB 连接。')
    if head.get('camera_model') == 'USB_STEREO' or not head.get('serial_no'):
        raise ValueError('当前帧率方案缺少 RealSense 头部配置，请在机器相机 profile 中配置。')
    if mode == 'auto':
        serial = str(head['serial_no'])
        for path in Path('/sys/bus/usb/devices').glob('*/serial'):
            try:
                if path.read_text().strip() == serial:
                    break
            except OSError:
                continue
        else:
            raise ValueError('未检测到 USB 双目或 profile 中的头部 RealSense；不会使用手部或底盘相机替代。')
    return head, f"RealSense {head.get('camera_model', '')}"
