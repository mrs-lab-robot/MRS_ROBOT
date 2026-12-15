#!/usr/bin/env bash
# OpenFlex immersive hand-eye preview | 54e373d | read-only, no control commands.
set -eo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="${MRS_PROJECT_ROOT:-$HOME/openflex_all}"
if [[ -z "${MRS_PROJECT_ROOT:-}" && -f "$HERE/../scripts/head-calibration.sh" ]]; then
  ROOT="$(cd -- "$HERE/.." && pwd)"
fi
ROOT="$(realpath -- "$ROOT")"
source "${ROS_SETUP:-/opt/ros/${ROS_DISTRO:-humble}/setup.bash}"
if [[ -f "$ROOT/openflex_ws/install/setup.bash" ]]; then
  source "$ROOT/openflex_ws/install/setup.bash"
fi
if [[ -f "$ROOT/.runtime/head-calibration/environment.sh" ]]; then
  source "$ROOT/.runtime/head-calibration/environment.sh"
fi
export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-2}"
export ROS_LOCALHOST_ONLY="${ROS_LOCALHOST_ONLY:-0}"
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
exec /usr/bin/python3 - "$ROOT" "$@" <<'PY'
import argparse
import subprocess
import os
from pathlib import Path
import sys
import threading
import time

import cv2
import numpy as np

REGIONS = (('UL','UP','UR'),('LEFT','CENTER','RIGHT'),('LL','DOWN','LR'))
FONT = cv2.FONT_HERSHEY_SIMPLEX
GREEN = (75, 235, 75)
RED = (70, 80, 255)
AMBER = (30, 210, 255)
WHITE = (245, 245, 245)


def label(im, text, xy, scale=.60, color=WHITE, thickness=1):
    cv2.putText(im, text, xy, FONT, scale, (0,0,0), thickness+2, cv2.LINE_AA)
    cv2.putText(im, text, xy, FONT, scale, color, thickness, cv2.LINE_AA)


def render_eye(image, corners, expected, detector, cfg, name, grid, width):
    # Coordinates are mapped back to native resolution before drawing.
    h, w = image.shape[:2]
    full = detector.annotated(image, corners, cfg, name)
    # The native annotation has a status at top; the independent top bar below
    # remains readable even when the two images are scaled for the screen.
    ok = corners is not None and len(corners) == expected
    dh = max(1, round(h * width / w))
    view = cv2.resize(full, (width,dh), interpolation=cv2.INTER_AREA if width < w else cv2.INTER_LINEAR)
    if grid:
        for k in (1,2):
            x, y = round(k*width/3), round(k*dh/3)
            cv2.line(view,(x,0),(x,dh-1),(15,15,15),3,cv2.LINE_AA)
            cv2.line(view,(x,0),(x,dh-1),AMBER,1,cv2.LINE_AA)
            cv2.line(view,(0,y),(width-1,y),(15,15,15),3,cv2.LINE_AA)
            cv2.line(view,(0,y),(width-1,y),AMBER,1,cv2.LINE_AA)
        for row in range(3):
            for col in range(3):
                label(view,REGIONS[row][col],(int(col*width/3)+7,int((row+1)*dh/3)-9),.45,AMBER)
    bar = np.zeros((66,width,3),np.uint8)
    if ok:
        p = corners.reshape(-1,2)
        cx,cy = p.mean(axis=0)
        lo,hi = p.min(axis=0),p.max(axis=0)
        xp,yp = 100*cx/w,100*cy/h
        ww,hh = 100*(hi[0]-lo[0])/w,100*(hi[1]-lo[1])/h
        row = min(2,max(0,int(3*cy/h)))
        col = min(2,max(0,int(3*cx/w)))
        def scaled(point):
            return tuple(np.rint(point*np.array([width/w,dh/h])).astype(int))
        # Outline the actual detected points, not a synthetic target.
        cv2.rectangle(view,scaled(lo),scaled(hi),GREEN,1,cv2.LINE_AA)
        center = scaled(np.array([cx,cy]))
        cv2.drawMarker(view,center,(0,0,0),cv2.MARKER_CROSS,18,3,cv2.LINE_AA)
        cv2.drawMarker(view,center,GREEN,cv2.MARKER_CROSS,18,1,cv2.LINE_AA)
        # All 72 corners remain visible even when the preview is scaled down.
        for point in p:
            cv2.circle(view,scaled(point),2,(0,0,0),-1,cv2.LINE_AA)
            cv2.circle(view,scaled(point),1,GREEN,-1,cv2.LINE_AA)
        # Redraw first/last IDs at a constant screen size.
        for idx in (0,expected-1):
            x,y = scaled(p[idx]); label(view,str(idx),(max(2,min(width-25,x+6)),max(16,min(dh-3,y-6))),.55,RED,1)
        label(bar,f'{name}: {expected}/{expected}  |  {REGIONS[row][col]}',(10,24),.64,GREEN,2)
        label(bar,f'Center X={xp:.1f}%  Y={yp:.1f}%  |  Span {ww:.1f}% x {hh:.1f}%', (10,51),.52)
    else:
        label(bar,f'{name}: NOT FOUND (0/{expected})',(10,24),.64,RED,2)
        label(bar,'Keep board fixed; check head pose / glare',(10,51),.53)
    return np.vstack((bar,view)),ok


class Latest:
    def __init__(self, detect_width=960):
        self.detect_width = detect_width
        self.cv = threading.Condition()
        self.seq = 0
        self.packet = None
        self.result = None
        self.error = None
        self.stop = False
    def push(self, msg):
        with self.cv:
            self.seq += 1
            self.packet = (self.seq, bytes(msg.data), time.monotonic())
            self.cv.notify()
    def work(self, detector, cfg, order, rate):
        seen = 0
        next_time = 0.0
        try:
            while True:
                with self.cv:
                    while not self.stop and (self.seq == seen or time.monotonic() < next_time):
                        timeout = max(.001,next_time-time.monotonic()) if self.seq != seen else None
                        self.cv.wait(timeout)
                    if self.stop:
                        return
                    seen, jpeg, recv = self.packet
                    detect_width = self.detect_width
                start = time.monotonic()
                image = cv2.imdecode(np.frombuffer(jpeg,np.uint8),cv2.IMREAD_COLOR)
                if image is None:
                    raise ValueError('Camera JPEG decode failed')
                detector.check_shape(image,cfg)
                left,right = detector.split_image(image,order)
                def get_corners(eye):
                    h,w=eye.shape[:2]
                    if detect_width >= w:
                        return detector.detect(eye,cfg)
                    hh=round(h*detect_width/w)
                    small=cv2.resize(eye,(detect_width,hh),interpolation=cv2.INTER_AREA)
                    points=detector.detect(small,cfg)
                    if points is not None:
                        points=(points+.5)*np.array([w/detect_width,h/hh])-.5
                    return points
                lc,rc=get_corners(left),get_corners(right)
                end = time.monotonic()
                with self.cv:
                    self.result = (seen,recv,end,end-start,left,right,lc,rc,detect_width)
                next_time = start + 1.0/rate
        except Exception as exc:
            with self.cv:
                self.error = str(exc)


def main():
    root = Path(sys.argv[1])
    p = argparse.ArgumentParser(description='Immersive hand-eye raw image preview (no calibration data saved).')
    p.add_argument('--stereo-session',default='openflex-20mm-03-immersive-v1',help='validated immersive stereo session')
    p.add_argument('--domain',type=int,default=None,help='override ROS_DOMAIN_ID after environment setup')
    p.add_argument('--rate',type=float,default=2.0,help='maximum detection updates/s; actual rate depends on CPU')
    p.add_argument('--detect-width',type=int,default=1920,choices=[960,1280,1920],help='preview detection width per eye; 1920 uses exact probe resolution')
    p.add_argument('--display-width',type=int,default=1600,help='combined display width in pixels; independent of detector width')
    a = p.parse_args(sys.argv[2:])
    if not 0.1 <= a.rate <= 15 or not 1000 <= a.display_width <= 3840:
        p.error('--rate must be 0.1..15 and --display-width 1000..3840')
    if a.domain is not None:
        if not 0 <= a.domain <= 232: p.error('--domain must be 0..232')
        os.environ['ROS_DOMAIN_ID']=str(a.domain)
    rel = root/'openflex_ws/src/openflex_head/openarmx_head_visio_h264'
    if subprocess.check_output(['git','-C',str(root),'rev-parse','HEAD'],text=True).strip() != '54e373db91ac4916d28281c7f5cc421eacd411ac':
        raise ValueError('Expected Git 54e373d')
    if Path(a.stereo_session).name!=a.stereo_session or a.stereo_session in ('','.','..'):
        raise ValueError('Invalid stereo session name')
    sys.path.insert(0,str(rel/'scripts/calibration'))
    import head_fisheye_calibration as detector
    base=root/'.runtime/head-calibration'/a.stereo_session
    cal,_=detector.validated_parameters(base)
    cfg=cal['config']
    if cal.get('profile')!='immersive-equirectangular-v1' or cfg['output']['equirectangular_fov_deg']!=[160.,120.]:
        raise ValueError('Expected validated immersive 160x120 calibration')
    if cfg['board'] != {'inner_corners':[9,8],'square_size_m':.020} or cfg['camera']['sbs_size'] != [3840,1080]:
        raise ValueError('Expected measured 20 mm board [9,8] and 3840x1080 SBS')
    a.source_order=cal['source_order']
    if a.source_order!='right-left':
        raise ValueError('Expected physically verified right-left input for this rig; recheck eye order')
    if os.environ.get('ROS_DOMAIN_ID')!='2':
        raise ValueError('Expected ROS_DOMAIN_ID=2')
    cv2.setNumThreads(2)
    if not os.environ.get('DISPLAY') and not os.environ.get('WAYLAND_DISPLAY'):
        raise RuntimeError('No graphical display. Run in the robot desktop terminal (or working X11 forwarding).')
    import rclpy
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import CompressedImage
    latest = Latest(a.detect_width)
    rclpy.init(args=[])
    node = None
    worker = None
    window = 'OpenFlex immersive hand-eye | Q/ESC quit, G grid, F full/fast'
    try:
        node = rclpy.create_node('head_calibration_live_preview')
        sub = node.create_subscription(CompressedImage,cfg['camera']['topic'],latest.push,qos_profile_sensor_data)
        print(f'ROS_DOMAIN_ID={os.environ.get("ROS_DOMAIN_ID","0")}  ROS_LOCALHOST_ONLY={os.environ.get("ROS_LOCALHOST_ONLY","0")}')
        print(f'Topic: {cfg["camera"]["topic"]} | native 3840x1080 | 20mm [9,8] | raw order {a.source_order}')
        print('Read-only preview. No formal samples or calibration files are written. Q/Esc exits; G grid; F full/fast.')
        print('FAST is a positioning aid only; use FULL 1920 for probe-equivalent detection and final review.')
        cv2.namedWindow(window,cv2.WINDOW_NORMAL)
        width = a.display_width//2
        image_h = round(width*1080/1920)
        cv2.resizeWindow(window,width*2,image_h+106)
        worker = threading.Thread(target=latest.work,args=(detector,cfg,a.source_order,a.rate),daemon=True)
        worker.start()
        grid=False; old_key=None; canvas=None; frame=None; last_draw=0.0
        last_notice=time.monotonic()
        window_seen=False; invisible_since=None
        exit_reason='ROS shutdown'
        print('Preview window started. Waiting for ROS images...')
        fast_width=a.detect_width if a.detect_width<1920 else 960
        while rclpy.ok():
            rclpy.spin_once(node,timeout_sec=.015)
            with latest.cv:
                result,error,packet,requested = latest.result,latest.error,latest.packet,latest.detect_width
            if error:
                raise RuntimeError(error)
            now=time.monotonic()
            if now-last_notice >= 5.0:
                if packet is None:
                    print('Waiting for ROS images: check camera publisher, ROS domain and localhost settings.')
                elif result is None:
                    print('ROS image received; waiting for first corner detection.')
                last_notice=now
            if result is not None:
                seq,recv,end,duration,left,right,lc,rc,det_width=result
                key=(seq,grid)
                if key!=old_key:
                    l,okl=render_eye(left,lc,72,detector,cfg,'PHYSICAL LEFT',grid,width)
                    r,okr=render_eye(right,rc,72,detector,cfg,'PHYSICAL RIGHT',grid,width)
                    canvas=np.hstack((l,r)); old_key=key
                    cv2.line(canvas,(width,0),(width,canvas.shape[0]-1),(210,210,210),2)
                # Never put old corner coordinates on a newer image. Every
                # visible pair is the exact frame used by the detector.
                age=now-recv
                raw_age=now-packet[2] if packet else float('inf')
                if raw_age>2.0:
                    msg='NO NEW ROS IMAGE - displayed frame is stale'; color=RED
                elif requested != det_width:
                    msg='SWITCHING DETECTION MODE'; color=AMBER
                elif now-end>max(2.0,2.0*duration):
                    msg='WAITING FOR DETECTOR - displayed frame is old'; color=AMBER
                else:
                    msg='BOTH 72/72 - ' + ('check sharpness and IDs' if det_width==1920 else 'verify in FULL mode') if okl and okr else 'NOT READY - both eyes need 72 corners'
                    color=GREEN if okl and okr else RED
                mode='FULL' if det_width==1920 else 'FAST'
                footer=np.zeros((40,width*2,3),np.uint8)
                label(footer,f'{mode} {det_width} | {msg} | {duration*1000:.0f} ms | age {age:.1f}s | F/G/Q',(10,26),.52,color)
                frame=np.vstack((canvas,footer))
            else:
                frame=np.zeros((image_h+106,width*2,3),np.uint8)
                msg='Waiting for first ROS image...' if packet is None else 'Image received; detecting corners...'
                label(frame,msg,(20,45),.8,AMBER,2)
            # Keep the GUI event loop responsive while full-resolution detection runs.
            if now-last_draw>=.06:
                cv2.imshow(window,frame); last_draw=now
            k=cv2.waitKey(1)&0xff
            if k in (27,ord('q'),ord('Q')):
                exit_reason='Q/Esc pressed'; break
            if k in (ord('g'),ord('G')): grid=not grid
            if k in (ord('f'),ord('F')):
                with latest.cv:
                    latest.detect_width = fast_width if latest.detect_width==1920 else 1920
                    latest.cv.notify_all()
                print('Detection mode requested:',latest.detect_width)
            # Some HighGUI backends report 0/-1 before the first map, or
            # do not implement visibility. Never treat initial invisibility
            # as an exit. Q/Esc and Ctrl+C work on all supported backends.
            try:
                visible=cv2.getWindowProperty(window,cv2.WND_PROP_VISIBLE)
            except cv2.error:
                visible=None
            if visible is not None and visible >= 1:
                window_seen=True; invisible_since=None
            elif window_seen and visible is not None:
                if invisible_since is None: invisible_since=now
                elif now-invisible_since >= 0.8:
                    exit_reason='window closed or hidden'; break
    except KeyboardInterrupt:
        exit_reason='Ctrl+C'
    finally:
        with latest.cv:
            latest.stop=True; latest.cv.notify_all()
        if worker is not None: worker.join(timeout=1.0)
        cv2.destroyAllWindows()
        if node is not None: node.destroy_node()
        if rclpy.ok(): rclpy.shutdown()
    print('Preview stopped:',exit_reason)
    return 0

if __name__=='__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError, RuntimeError, cv2.error) as exc:
        print(f'ERROR: {exc}',file=sys.stderr)
        sys.exit(1)
PY
