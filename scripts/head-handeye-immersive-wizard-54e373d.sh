#!/usr/bin/env bash
# OpenFlex immersive hand-eye only | 54e373d | no motor commands.
# Copy into ~/openflex_all/scripts/ or run from any directory with --root.
set -eo pipefail
export PYTHONNOUSERSITE=1
export PYTHONUNBUFFERED=1
exec /usr/bin/python3 - "$@" <<'PY'
import argparse
import datetime as dt
import hashlib
import fcntl
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time

BASE = '54e373db91ac4916d28281c7f5cc421eacd411ac'
REL = Path('openflex_ws/src/openflex_head/openarmx_head_visio_h264')
CODE = REL / 'scripts/calibration'
CFG = REL / 'config/checkerboard_10x9_20mm.example.yaml'
JOINTS = ('openarmx_head_pitch_joint', 'openarmx_head_yaw_joint')
parser = argparse.ArgumentParser(description='OpenFlex 沉浸模式手眼标定向导（不发布控制命令）')
parser.add_argument('--root', type=Path, default=Path.home()/'openflex_all')
parser.add_argument('--session', default='openflex-20mm-03-immersive-v1')
parser.add_argument('--handeye-session', default='head-immersive-01')
parser.add_argument('--domain', type=int, default=2)
parser.add_argument('--joint-topic', default='/joint_states')
parser.add_argument('--urdf', type=Path, help='可选：实际机器人展开后的 URDF')
parser.add_argument('--handeye-train', type=int, default=30)
parser.add_argument('--handeye-validation', type=int, default=10)
parser.add_argument('--review-sample', metavar='SPLIT:ID', help='重新复核指定手眼样本，如 train:0004 或 validation:0002')
parser.add_argument('--preview', action='store_true', help='自动尝试打开角点预览（需桌面环境）')
args = parser.parse_args()
for name in (args.session, args.handeye_session):
    if not re.fullmatch(r'[A-Za-z0-9_-]+', name): parser.error('会话名仅允许字母、数字、下划线、连字符')
if args.handeye_train<20 or args.handeye_validation<10:
    parser.error('训练至少20组，独立验证至少10组；推荐使用默认数量')
root = args.root.expanduser().resolve()
if not root.is_dir(): parser.error(f'仓库根目录不存在: {root}')
base = root/'.runtime/head-calibration'/args.session
he = base/'handeye'/args.handeye_session
state = he/'.wizard-immersive'
hestate = state
log = state/'wizard.log'
try:
    tty = open('/dev/tty', 'r', encoding='utf-8')
except OSError:
    sys.exit('需要交互式终端（SSH 请分配 TTY），不能通过管道运行。')

if not (base/'calibration.json').is_file(): sys.exit('缺少已求解的沉浸模式双目会话，不能创建手眼会话。')
state.mkdir(parents=True,exist_ok=True)
lock=(state/'lock').open('a')
try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
except BlockingIOError: sys.exit('此双目会话已有向导在运行；请关闭另一个实例。')

class Stop(Exception): pass

def now(): return dt.datetime.now().astimezone().isoformat(timespec='seconds')
def say(msg=''):
    print(msg, flush=True)
    state.mkdir(parents=True,exist_ok=True)
    with log.open('a',encoding='utf-8') as f: f.write(str(msg)+'\n')
def ask(msg):
    print(msg, end='', flush=True)
    line=tty.readline()
    if not line or line.strip().lower()=='q': raise Stop('用户暂停；已保存数据保留。')
    return line.strip()
def confirm(msg):
    say(msg)
    while True:
        a=ask('确认全部满足后按 Enter（q 暂停）：')
        if a=='': return
        say('请输入 Enter 或 q。')
def section(n,title):
    write(state/'status.json',{'status':'running','stage':n,'title':title,'time':now()})
    say('\n'+'='*68+'\n'+f'[{n}/5] {title}\n'+'='*68)
def fail(msg): raise Stop('[阻止继续] '+msg)
def read(p): return json.loads(p.read_text(encoding='utf-8'))
def write(p,obj):
    p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_name(p.name+'.tmp')
    tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    tmp.replace(p)
def sha(p):
    if not p.is_file(): return None
    h=hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''): h.update(chunk)
    return h.hexdigest()
def run(cmd, required=True):
    cmd=[str(v) for v in cmd]; say('\n[执行] '+shlex.join(cmd))
    proc=subprocess.Popen(cmd,cwd=root,stdin=tty,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                          text=True,encoding='utf-8',errors='replace',bufsize=1,env=env)
    lines=[]
    try:
        for line in proc.stdout:
            line=line.rstrip('\n'); lines.append(line); say(line)
            if 'SKIP:' in line:
                hints=[('head moving','头部仍在运动：停止并保持稳定，再回车。'),('insufficient fresh bracketing feedback','关节反馈不足：确认两个实测关节正在发布、时间戳有效；检查后再回车。'),('timestamp gap too large','时间差过大：检查ROS时间基准与反馈频率，不要盲目放宽阈值。'),('static window too short','静止窗口不足：检查关节反馈连续性，头部停稳再回车。'),('Both eyes must detect','棋盘未完整识别：保持固定板，调整头部角度，确保两眼可见。'),('both eyes must detect','两眼角点未全部检测：保持固定板，只安全调整头部姿态或改善光照，停稳再回车。'),('Head pose too similar','头部姿态重复：在安全范围内明显改变 pitch 或 yaw，停稳再回车。'),('Board PnP/stereo consistency','双目一致性未通过：检查角点编号、图像清晰度和双目参数。')]
                for key,hint in hints:
                    if key in line: say('[操作建议] '+hint); break
                else: say('[操作建议] 检查上方原因，调整后回车重试；q暂停。')
        rc=proc.wait()
    except KeyboardInterrupt:
        if proc.poll() is None:
            proc.terminate()
            try: proc.wait(timeout=5)
            except subprocess.TimeoutExpired: proc.kill(); proc.wait()
        raise
    say(f'[退出码] {rc}')
    if rc and required: fail('程序未通过。检查上述原始输出，修复后用相同会话重启向导。')
    return rc,'\n'.join(lines)
def hand(command,*a,**kw): return run([root/'scripts/head-handeye-calibration.sh',command,'--stereo-session',args.session,'--session',args.handeye_session,*a],**kw)
def ros(*cmd,required=True):
    return run(['bash','-c', '''set -e
source "${ROS_SETUP:-/opt/ros/${ROS_DISTRO:-humble}/setup.bash}"
if [ -f openflex_ws/install/setup.bash ]; then source openflex_ws/install/setup.bash; fi
if [ -f .runtime/head-calibration/environment.sh ]; then source .runtime/head-calibration/environment.sh; fi
exec "$@"''','ros',*cmd],required=required)
def show(p):
    say('查看文件：'+str(p))
    if shutil.which('xdg-open') and (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')):
        subprocess.Popen(['xdg-open',str(p)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
    else: say('当前无图形桌面；请在机器人桌面或通过 SSH/SCP 查看该文件。')
def manifest(folder): return folder/'pairs.jsonl'
def records(folder):
    f=manifest(folder)
    if not f.exists(): return []
    rows=[json.loads(s) for s in f.read_text(encoding='utf-8').splitlines() if s.strip()]
    ids=[r['id'] for r in rows]
    if len(set(ids))!=len(ids): fail(f'重复样本 ID: {f}')
    for r in rows:
        for key in ('left','right'):
            if not (folder/r[key]).is_file(): fail(f'原图缺失: {folder/r[key]}')
    return rows

def rowhash(r): return hashlib.sha256(json.dumps(r,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def approvals(folder):
    p=folder/'.wizard-approved.json'
    return read(p) if p.exists() else {}
def approved(folder,r): return approvals(folder).get(r['id'])==rowhash(r)
def reject(folder,r,reason):
    # Keep all source images and original manifest backup; only exclude the selected row.
    rows=records(folder); f=manifest(folder)
    if r not in rows: fail('待排除记录不在清单中。')
    backup=folder/'.wizard-rejected'/f'{time.time_ns()}-{r["id"]}'
    backup.mkdir(parents=True)
    shutil.copy2(f,backup/'pairs-before.jsonl')
    write(backup/'rejected.json',{'reason':reason,'record':r,'time':now()})
    tmp=f.with_name(f.name+'.tmp')
    tmp.write_text(''.join(json.dumps(x,ensure_ascii=False,allow_nan=False)+'\n' for x in rows if x!=r),encoding='utf-8')
    tmp.replace(f)
    ap=approvals(folder); ap.pop(r['id'],None); write(folder/'.wizard-approved.json',ap)
    say(f'[已排除] {r["id"]}；原图未删除，原清单备份 {backup}')

def preview(folder,r,handeye):
    import cv2
    import numpy as np
    import head_fisheye_calibration as fisheye
    conf=read(base/'calibration.json')['config']
    views=[]
    for side in ('left','right'):
        image=cv2.imread(str(folder/r[side])); points=fisheye.detect(image,conf)
        if points is None: fail(f'复检角点失败: {folder}/{r["id"]}/{side}；请人工核对原图。')
        gray=cv2.cvtColor(image,cv2.COLOR_BGR2GRAY)
        xy=points.reshape(-1,2); h,w=gray.shape
        ctr=xy.mean(axis=0)/[w,h]
        span=(xy.max(axis=0)-xy.min(axis=0))/[w,h]
        say(f'  {side}: {len(xy)}/72 点；中心=({ctr[0]*100:.1f}%, {ctr[1]*100:.1f}%)；覆盖宽高={span[0]*100:.1f}%/{span[1]*100:.1f}%；灰度均值={gray.mean():.1f}')
        views.append(fisheye.annotated(image,points,conf,side))
    p=folder/'.wizard-review.jpg'; fisheye.save_image(p,np.hstack(views))
    if handeye:
        say('  实际关节角：'+', '.join(f'{j}={math.degrees(r["joints_rad"][j]):.2f}°' for j in JOINTS))
        say('  原图重投影 RMS 左/右：'+', '.join(f'{x:.3f} px' for x in r['pnp_rms_px']))
        for j in JOINTS:
            d=r['feedback'][j]; s=r['message_stamp_ns']
            say(f'  {j}: 前/后时间差={(s-d["before_ns"])/1e6:.2f}/{(d["after_ns"]-s)/1e6:.2f} ms；静止波动={math.degrees(d["spread_rad"]):.4f}°；样本={d["samples"]}')
    return p

def review(folder,r,handeye,split):
    already=approved(folder,r)
    if handeye and split=='validation':
        import cv2,numpy as np
        rot=np.asarray(r['base_from_head'])[:3,:3]
        train=records(he/'train')
        closest=min(math.degrees(float(np.linalg.norm(cv2.Rodrigues(np.asarray(t['base_from_head'])[:3,:3].T@rot)[0]))) for t in train)
        if not already or closest<2: say(f'  与所有训练姿态最小旋转距离={closest:.3f}°（要求 ≥2°）')
        if closest<2:
            say('[不合格] 与训练姿态过近，自动归档排除清单记录，保留原图。')
            reject(folder,r,'validation pose <2 degrees from training'); return False
    if already: return True
    say(f'[待人工复核] 样本 {r["id"]} 已保存，但还未计入向导验收。')
    try:
        p=preview(folder,r,handeye)
    except (Stop,ValueError) as err:
        say(f'[复检失败] {err}')
        confirm('该组不能作为有效数据；回车将其从清单中排除并保留原图，q暂停。')
        reject(folder,r,'preview recheck failed: '+str(err)); return False
    say('角点预览：'+str(p))
    if args.preview: show(p)
    say('请检查：左右各72点、黑白边缘清楚、无拖影/严重反光、0与71在两眼对应同一物理角点。')
    if handeye: say('手眼额外要求：0与71也必须与之前所有姿态的物理角点一致；板、底盘、升降均未移动。')
    while True:
        a=ask('Enter=确认此组质量；v=打开预览；r=排除此组并重拍；q=暂停：').lower()
        if a=='v': show(p)
        elif a=='':
            ap=approvals(folder); ap[r['id']]=rowhash(r); write(folder/'.wizard-approved.json',ap)
            say(f'[通过] 样本 {r["id"]} 已人工确认。'); return True
        elif a=='r':
            reason=ask('输入客观采集缺陷（例如角点方向、模糊）；不能仅因误差高而排除：')
            if not reason: say('必须记录明确原因。'); continue
            reject(folder,r,reason); return False
        else: say('输入 Enter、v、r 或 q。')

def he_hint(i,split):
    train=[(p,y) for p in (20,10,0,-10,-20) for y in (-30,-15,0,15,30)]+[(-15,-22),(-5,22),(15,-22),(5,22),(-15,7)]
    val=[(-15,-7),(-5,-22),(5,-7),(15,7),(-15,22),(15,22),(5,-22),(-5,7),(15,-7),(-5,-7)]
    plan=train if split=='train' else val
    if i<=len(plan):
        p,y=plan[i-1]; return f'候选实际姿态 Pitch {p:+}°，Yaw {y:+}°；仅为建议，不必精确达到，必须安全、两眼可见且不同于已有姿态。'
    return '补充非平行旋转姿态：同时改变 pitch 和 yaw；避免与任何同组姿态接近。'

def collect(folder,split,target,handeye):
    folder.mkdir(parents=True,exist_ok=True)
    while True:
        rows=records(folder)
        for r in rows:
            if not approved(folder,r) or (handeye and split=='validation'): review(folder,r,handeye,split)
        rows=records(folder)
        n=len(rows)
        say(f'[进度] {"手眼" if handeye else "双目"} {split}: {n}/{target} 已确认。')
        if n>=target: return
        say(f'\n--- 第 {n+1}/{target} 组 ---')
        say(he_hint(n+1,split))
        say('回车前：标定板/底盘/升降固定；低速调整头部后停止1～2秒；两眼看清完整棋盘。' if handeye else '回车前：机器人和头部不动；调整棋盘后双手稳住；两眼看到全部角点且清晰。')
        say('接下来的底层采集提示出现后按 Enter 拍摄；若 SKIP，按提示调整后再按 Enter；q 退出本次并暂停向导。')
        prior={r['id'] for r in rows}
        extra=['--urdf',args.urdf.expanduser().resolve()] if args.urdf else []
        rc,_=hand('capture','--split',split,'--count','1','--joint-topic',args.joint_topic,'--confirm-fixed-board',*extra,required=False)
        added=[r for r in records(folder) if r['id'] not in prior]
        if rc or len(added)!=1: fail(f'本次未正常新增1组（退出码={rc}，新增={len(added)}）。已保存记录会在续采时复核。')
        review(folder,added[0],handeye,split)

def signature(folder):
    # Bind the actual accepted rows and image bytes to the solved/validated artifacts.
    h=hashlib.sha256()
    for r in records(folder):
        if not approved(folder,r): fail(f'存在未确认样本：{folder}/{r["id"]}')
        h.update(rowhash(r).encode())
        for side in ('left','right'): h.update(sha(folder/r[side]).encode())
    return h.hexdigest()
def checkpoint(p,inputs,outputs):
    current={'inputs':inputs,'outputs':{str(f):sha(f) for f in outputs}}
    return all(current['outputs'].values()) and p.exists() and read(p)==current

def mark(p,inputs,outputs):
    out={str(f):sha(f) for f in outputs}
    if not all(out.values()): fail('求解/验证输出缺失，不能记录通过。')
    write(p,{'inputs':inputs,'outputs':out})
# Joint probe executes inside the same ROS setup as capture; no commands are published.
JOINT_PROBE=r'''
import math,time,json,os,sys
import rclpy
from sensor_msgs.msg import JointState
from rclpy.qos import qos_profile_sensor_data
names=('openarmx_head_pitch_joint','openarmx_head_yaw_joint')
rows={n:[] for n in names}
rclpy.init(args=[]); node=rclpy.create_node('head_calibration_wizard_joint_check')
def cb(m):
    stamp=m.header.stamp.sec*1000000000+m.header.stamp.nanosec
    if len(m.name)!=len(m.position): return
    for n,v in zip(m.name,m.position):
        if n in rows and math.isfinite(v) and stamp>0: rows[n].append((stamp,v))
sub=node.create_subscription(JointState,sys.argv[1],cb,qos_profile_sensor_data)
end=time.monotonic()+5
while time.monotonic()<end: rclpy.spin_once(node,timeout_sec=.1)
node.destroy_node();rclpy.shutdown()
valid=True
for n,r in rows.items():
    count=len({s for s,v in r}); span=(max(s for s,v in r)-min(s for s,v in r))/1e9 if r else 0
    hz=(count-1)/span if span>0 else 0
    print(json.dumps({'joint':n,'samples':count,'span_s':span,'approx_hz':hz,'latest_deg':math.degrees(r[-1][1]) if r else None}))
    valid &= count>=4 and span>=.3 and hz>=10
print('ROS_DOMAIN_ID='+os.environ.get('ROS_DOMAIN_ID','0'))
sys.exit(0 if valid else 2)
'''
env=os.environ.copy();env['ROS_DOMAIN_ID']=str(args.domain);env['PYTHONNOUSERSITE']='1';env['PYTHONUNBUFFERED']='1'

try:
    say(f'\n{now()} OpenFlex 沉浸模式手眼标定 | 54e373d | {args.session}/{args.handeye_session}')
    section('01','版本、双目验收与文件完整性检查')
    if not (root/'.git').exists(): fail(f'不是预期 Git 仓库: {root}')
    if subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()!=BASE:
        fail('必须使用已核对的 54e373d 版本。')
    tracked=[str(CFG),str(CODE/'head_fisheye_calibration.py'),str(CODE/'head_immersive_calibration.py'),str(CODE/'head_handeye_calibration.py'),str(CODE/'test_head_handeye_calibration.py'),str(CODE/'test_head_immersive_calibration.py'),'scripts/head-handeye-calibration.sh','openflex_ws/src/openflex_integrated/openarmx_integrated_description']
    run(['git','diff','--exit-code',BASE,'--',*tracked])
    run(['/usr/bin/python3',root/CODE/'test_head_handeye_calibration.py'])
    run(['/usr/bin/python3',root/CODE/'test_head_immersive_calibration.py'])
    sys.path.insert(0,str(root/CODE))
    from head_fisheye_calibration import validated_parameters
    from head_handeye_calibration import load_chain, DEFAULT_URDF
    cal=base/'calibration.json'; sr=base/'validation-report.json'; maps=base/'maps'
    model,_=validated_parameters(base)
    report=read(sr)
    if model.get('profile')!='immersive-equirectangular-v1' or report.get('profile')!=model['profile'] or report.get('numeric_checks_passed') is not True:
        fail('缺少通过的沉浸模式验收；不允许跳过。')
    cfg=model['config']
    if cfg['board']!={'inner_corners':[9,8],'square_size_m':.02} or cfg['camera']['sbs_size']!=[3840,1080] or cfg['output']['equirectangular_fov_deg']!=[160.,120.] or model['source_order']!='right-left':
        fail('标定板、图像尺寸、球面范围或原始眼序不符合本次配置。')
    mm=read(maps/'manifest.json')
    if mm['calibration_sha256']!=sha(cal) or mm['map_sha256']['equirectangular']!=sha(maps/'equirectangular.yml.gz') or mm.get('output_eye_order')!='left-right' or mm.get('source_order')!=model['source_order']:
        fail('球面映射与标定文件不匹配。')
    if not (maps/'equirectangular-valid.png').is_file(): fail('缺少有效区域图。')
    urdf=(args.urdf or root/DEFAULT_URDF).expanduser().resolve()
    chain=load_chain(urdf)
    if (he/'session.json').exists():
        meta=read(he/'session.json')
        if meta.get('calibration_sha256')!=sha(cal) or meta.get('urdf_sha256')!=sha(urdf) or meta.get('chain')!=chain or meta.get('joint_topic')!=args.joint_topic or meta.get('ros_domain_id')!=str(args.domain):
            fail('已有手眼会话的标定/URDF/ROS配置变化，禁止混用。')
    say(f'[双目通过] baseline={model["baseline_m"]*1000:.3f} mm; angular P95={report["p95_epipolar_deg"]:.5f} deg; crossview P95={report["p95_crossview_rms_px"]:.4f} px')
    say('URDF: '+str(urdf)); say('球面映射已核验，仅离线使用，不改变实时视频。')
    if args.review_sample:
        key,sep,rid=args.review_sample.partition(':')
        folders={'handeye-train':he/'train','handeye-validation':he/'validation','train':he/'train','validation':he/'validation'}
        if not sep or key not in folders: fail('--review-sample 应为 train:0001 或 validation:0001')
        folder=folders[key]
        if not any(r['id']==rid for r in records(folder)): fail('指定样本不存在。')
        ap=approvals(folder); ap.pop(rid,None); write(folder/'.wizard-approved.json',ap)
        say(f'[待复核] {key}/{rid}')
    confirm('确认机械支撑已修复、头部可安全运动、急停可用；物理眼序与基线已核对；不允许两个头部控制源同时工作。')
    ros('ros2','topic','info',cfg['camera']['topic'],'-v')
    section('02','手眼准备 / 固定板 / 实际关节反馈')
    if (he/'session.json').exists():
        confirm('恢复手眼会话：必须确认标定板、底盘、升降及相机安装自第一次手眼采集起从未移动。若无法确认，q退出并使用新的 --handeye-session 重采。')
    else:
        confirm('现在将棋盘刚性固定在约45～70cm处（可按视野调整），固定底盘、升降、双臂；仅允许头部 pitch/yaw 低速转动。预检所有拟用姿态的安全性和双眼可见性。板从第一组正式采集起直到训练和验证结束绝不能移动。')
    ros('ros2','topic','info',args.joint_topic,'-v')
    rc,out=ros('/usr/bin/python3','-c',JOINT_PROBE,args.joint_topic,required=False)
    if rc or f'ROS_DOMAIN_ID={args.domain}' not in out: fail('关节反馈不足、ROS域错误或缺少有效时间戳。检查实际反馈话题。')
    confirm('确认上述两个关节是实测反馈，不是仿真或目标值；相机安装在 head_yaw_link；保持板方向标记与角点0一致。关节角候选仅作引导，程序不会下发运动。')
    section('03','手眼训练采集 + 外参求解')
    collect(he/'train','train',args.handeye_train,True)
    hs=he/'handeye.json'; hv=he/'handeye-validation.json'; hd=he/'registration-draft.json'
    hi={'train':signature(he/'train'),'calibration':sha(cal),'session':sha(he/'session.json')}
    if checkpoint(hestate/'solve.json',hi,[hs]): say('[复用] 手眼训练和结果未变。')
    else:
        confirm('有效训练姿态已达标。程序将检查两轴旋转激励并比较 Tsai/Park/Horaud 候选。')
        rc,_=hand('solve',required=False)
        if rc: fail('手眼求解失败。检查固定板/物理角点方向、实际关节反馈及两轴激励。保持板、底盘和原始数据不动，检查明确的采集质量问题。')
        mark(hestate/'solve.json',hi,[hs])
    sol=read(hs); say(f'[求解成功] 方法={sol["method"]}；训练指标={sol["training"]}；旋转激励={sol["rotation_excitation_deg"]}°')
    section('04','手眼独立验证')
    confirm('仍保持同一固定板、底盘和升降。只转头，采集不同于训练集的姿态；每个验证姿态距任一训练姿态至少2°。')
    collect(he/'validation','validation',args.handeye_validation,True)
    hvi={'solution':sha(hs),'validation':signature(he/'validation')}
    if not (checkpoint(hestate/'validate.json',hvi,[hv]) and read(hv).get('numeric_checks_passed') is True):
        rc,_=hand('validate',required=False)
        if rc: fail('手眼独立验证未通过。查看 handeye-validation.json（若已生成），检查固定板是否移动、URDF/关节零位、两轴运动丰富度及图像误差；不要仅为通过而降低阈值。')
        if read(hv).get('numeric_checks_passed') is not True: fail('手眼数值验证未通过。')
        mark(hestate/'validate.json',hvi,[hv])
    d=read(hv); say(f'[手眼通过] 验证组={d["validation_count"]}（≥10）；位置RMS={d["translation_rms_mm"]:.3f} mm（≤3）；旋转RMS={d["rotation_rms_deg"]:.3f}°（≤0.5）；双眼重投影P95={d["p95_reprojection_px"]:.3f} px（≤2）')
    section('05','导出与最终报告')
    hand('export'); draft=read(hd)
    if draft['registration']['enabled'] is not False or draft['registration']['timestampClock']!='unverified': fail('配准草稿安全状态不正确。')
    say('[完成] 沉浸模式手眼标定数值验收通过；已导出默认禁用的逐眼配准草稿。')
    for p in (cal,sr,maps/'manifest.json',hs,hv,hd,log): say(str(p))
    write(state/'completion.json',{'finished':now(),'calibration_sha256':sha(cal),'handeye_sha256':sha(hs),'stereo_validation':report,'handeye_validation':d,'registration_enabled':False,'note':'Offline numeric checks only; realtime remap and dynamic synchronization still require implementation and hardware acceptance.'})
    write(state/'status.json',{'status':'complete','stage':'05','time':now(),'result':str(hd)})
    say('仍需实测映射接入实时图传、关节/图像时钟验证及 VR 虚实配准验收；本向导未修改曝光、URDF、控制和生产配置。')
except (Stop,KeyboardInterrupt,EOFError) as e:
    previous=read(state/'status.json') if (state/'status.json').exists() else {}
    write(state/'status.json',{**previous,'status':'paused_or_blocked','reason':str(e) or '用户中断','time':now()})
    say(f'\n[已暂停/未完成] {e or "用户中断"}。重启同一会话可继续；手眼阶段必须保持固定板不动。日志：{log}')
    sys.exit(130 if isinstance(e,KeyboardInterrupt) else 1)
except Exception as e:
    previous=read(state/'status.json') if (state/'status.json').exists() else {}
    write(state/'status.json',{**previous,'status':'error','reason':str(e),'time':now()})
    say(f'\n[错误] {type(e).__name__}: {e}。数据保留，检查日志 {log}。')
    sys.exit(1)
finally:
    tty.close()
    lock.close()
PY
