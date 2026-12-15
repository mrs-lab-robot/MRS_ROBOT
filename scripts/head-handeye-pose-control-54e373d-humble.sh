#!/usr/bin/env bash
# OpenFlex 54e373d | ROS2 Humble callback fix | hand-eye pose selector; no motion unless --execute and armed.
set -eo pipefail
ROOT="${OPENFLEX_ROOT:-$HOME/openflex_all}"
# Listing the plan needs no ROS installation.
if [[ " ${*} " != *" --list "* && " ${*} " != *" --help "* && " ${*} " != *" -h "* ]]; then
    cd "$ROOT"
    source "${ROS_SETUP:-/opt/ros/humble/setup.bash}"
    source "$ROOT/openflex_ws/install/setup.bash"
    if [[ -f "$ROOT/.runtime/head-calibration/environment.sh" ]]; then
        source "$ROOT/.runtime/head-calibration/environment.sh"
    fi
    export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-2}"
fi
export PYTHONNOUSERSITE=1 PYTHONUNBUFFERED=1
exec /usr/bin/python3 - "$@" <<'PY'
import argparse, math, os, sys, time, select, termios, tty, collections, subprocess, fcntl

BASE='54e373db91ac4916d28281c7f5cc421eacd411ac'
TRAIN=[(p,y) for p in (20,10,0,-10,-20) for y in (-30,-15,0,15,30)]+[(-15,-22),(-5,22),(15,-22),(5,22),(-15,7)]
VALID=[(-15,-7),(-5,-22),(5,-7),(15,7),(-15,22),(15,22),(5,-22),(-5,7),(15,-7),(-5,-7)]
NAMES=['openarmx_head_yaw_joint','openarmx_head_pitch_joint']
CTRL='head_forward_position_controller'
TOPIC='/'+CTRL+'/commands'
# Tighter starting envelope than URDF: do not automatically recover from outside it.
LIMITS=[(-35,35),(-22,22)]  # yaw, pitch; deg
RATE=20.0
TOL=math.radians(.5)
SPREAD=math.radians(.15)
MAX_LAG=math.radians(2.0)

ap=argparse.ArgumentParser(description='OpenFlex hand-eye pose controller, 30 train / 10 validation. No motion by default.')
ap.add_argument('--phase',choices=['train','validation'],default='train')
ap.add_argument('--start',type=int,default=1,help='first group selected (1-based)')
ap.add_argument('--execute',action='store_true',help='enable real head motion after manual ARM confirmation')
ap.add_argument('--list',action='store_true',help='print pose table, no ROS or motion')
ap.add_argument('--speed',type=float,default=2.0,help='command ramp deg/s per joint, 0.5 to 5 (default 2)')
a=ap.parse_args(); plan=TRAIN if a.phase=='train' else VALID
if not 1<=a.start<=len(plan): ap.error('invalid --start for phase')
if not math.isfinite(a.speed) or not .5<=a.speed<=5: ap.error('--speed must be 0.5..5 deg/s')
def table():
    print(f'{a.phase}: {len(plan)} poses (actual joint angles, degrees)')
    for i,(p,y) in enumerate(plan,1): print(f'{i:02d}: Pitch {p:+3d} deg   Yaw {y:+3d} deg')
if a.list or not a.execute:
    table()
    if not a.list: print('READ ONLY: add --execute to enable motion after safety checks.')
    sys.exit(0)
# Python source is supplied via a heredoc: reopen the real terminal for keys.
try:
    sys.stdin=open('/dev/tty','r',encoding='utf-8')
except OSError:
    sys.exit('ERROR: run in an interactive terminal, not via pipe.')
if not sys.stdin.isatty(): sys.exit('ERROR: no controlling TTY.')
if os.environ.get('ROS_DOMAIN_ID','0')!='2': sys.exit('ERROR: expected ROS_DOMAIN_ID=2; check environment.sh.')
if subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()!=BASE:
    sys.exit('ERROR: repository HEAD is not the verified 54e373d commit.')
# Reject local modifications to tracked robot/control/runtime sources.
if subprocess.call(['git','diff','--quiet','HEAD','--','openflex_ws/src/openflex_head','openflex_ws/src/openflex_integrated','MRS_VR']):
    sys.exit('ERROR: tracked robot/control files differ from the verified commit. Review before movement.')
lockdir=os.path.join(os.path.expanduser('~'),'.cache','openflex-handeye')
os.makedirs(lockdir,exist_ok=True)
lock=open(os.path.join(lockdir,'head-motion.lock'),'a')
try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
except BlockingIOError: sys.exit('ERROR: another local pose-control script is running.')

import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import JointState
from std_msgs.msg import Float64MultiArray
from controller_manager_msgs.srv import ListControllers
from rcl_interfaces.srv import GetParameters
from rcl_interfaces.msg import ParameterType

class Stop(Exception): pass

def degrees(q): return tuple(math.degrees(v) for v in q)
def distance(q,t): return max(abs(x-y) for x,y in zip(q,t))
def within(q): return all(math.isfinite(v) and lo<=math.degrees(v)<=hi for v,(lo,hi) in zip(q,LIMITS))
def full_name(ep): return ep.node_namespace.rstrip('/')+'/'+ep.node_name

def get_gid(v):
    try: return bytes(v)
    except (TypeError,ValueError): return None

class Controller(Node):
    def __init__(self):
        super().__init__('head_handeye_pose_control_'+str(os.getpid()))
        self.q=None; self.received=0.; self.stamp=0; self.samples=collections.deque(maxlen=500)
        self.external=None; self.own_gids=set(); self.monitor=False
        self.pending_commands=collections.deque(maxlen=80)
        self.state_sub=self.create_subscription(JointState,'/joint_states',self.on_state,qos_profile_sensor_data)
        self.pub=None; self.command_sub=None
        self.lc=self.create_client(ListControllers,'/controller_manager/list_controllers')
        self.pc=self.create_client(GetParameters,'/'+CTRL+'/get_parameters')
    def on_state(self,msg):
        try:
            q=tuple(float(msg.position[msg.name.index(n)]) for n in NAMES)
        except (ValueError,IndexError): return
        stamp=int(msg.header.stamp.sec)*1000000000+int(msg.header.stamp.nanosec)
        if stamp<=self.stamp or not all(math.isfinite(v) for v in q): return
        age=(self.get_clock().now().nanoseconds-stamp)*1e-9
        if not -.2<=age<=.5: return
        self.stamp=stamp; self.q=q; self.received=time.monotonic()
        self.samples.append((self.received,q))
    def on_command(self,msg):
        if not self.monitor: return
        now=time.monotonic()
        while self.pending_commands and now-self.pending_commands[0][0]>2.0:
            self.pending_commands.popleft()
        q=tuple(msg.data)
        for i,(_,expected) in enumerate(self.pending_commands):
            if q==expected:
                del self.pending_commands[i]
                return
        self.external='Unexpected head command received; stop sending setpoints.'
    def spin(self,dt=0.): rclpy.spin_once(self,timeout_sec=dt)
    def call(self,client,req):
        if not client.wait_for_service(timeout_sec=3.): raise Stop('ROS controller service unavailable: '+client.srv_name)
        f=client.call_async(req); end=time.monotonic()+4.
        while not f.done() and time.monotonic()<end and rclpy.ok(): self.spin(.05)
        if not f.done() or f.result() is None: raise Stop('Controller service timeout: '+client.srv_name)
        return f.result()
    def check_controller(self):
        ctrls=self.call(self.lc,ListControllers.Request()).controller
        c=next((x for x in ctrls if x.name==CTRL),None)
        if c is None or c.state!='active' or c.type!='forward_command_controller/ForwardCommandController':
            raise Stop('Expected active head ForwardCommandController not found.')
        expected={n+'/position' for n in NAMES}
        if not expected.issubset(set(c.claimed_interfaces)): raise Stop('Head position interfaces not claimed by expected controller.')
        req=GetParameters.Request(); req.names=['joints','interface_name']
        v=self.call(self.pc,req).values
        if len(v)!=2 or v[0].type!=ParameterType.PARAMETER_STRING_ARRAY or list(v[0].string_array_value)!=NAMES or v[1].string_value!='position':
            raise Stop('Runtime controller joint order/interface mismatch; no motion.')
    def graph(self,require_own=True):
        state_sources=[full_name(e) for e in self.get_publishers_info_by_topic('/joint_states')]
        if state_sources!=['/joint_state_broadcaster']:
            raise Stop('Expected a single /joint_state_broadcaster feedback publisher; found '+str(state_sources))
        own=[]; others=[]
        my='/'+self.get_name()
        for ep in self.get_publishers_info_by_topic(TOPIC):
            name=full_name(ep)
            if name==my: own.append(ep)
            else: others.append(name)
        if others:
            raise Stop('Other head command publishers: '+', '.join(others)+'; close/disable their head control first.')
        if require_own:
            if len(own)!=1: raise Stop('Own publisher not uniquely discovered.')
            self.own_gids={get_gid(own[0].endpoint_gid)}
            if None in self.own_gids: raise Stop('Cannot verify own publisher GID.')
            subs=[full_name(e) for e in self.get_subscriptions_info_by_topic(TOPIC)]
            if '/'+CTRL not in subs: raise Stop('Expected controller command subscriber missing.')
        return others
    def check_state(self):
        if self.external: raise Stop(self.external)
        if self.q is None or time.monotonic()-self.received>.3: raise Stop('Missing/stale real joint feedback (>0.3 s).')
        age=(self.get_clock().now().nanoseconds-self.stamp)*1e-9
        if not -.2<=age<=.5: raise Stop('Joint feedback header timestamp is stale or incompatible with ROS clock.')
        if not within(self.q): raise Stop('Actual joint pose outside conservative envelope; no automatic recovery.')
    def wait_feedback(self):
        end=time.monotonic()+5
        while time.monotonic()<end:
            self.spin(.05)
            if self.q is not None and len(self.samples)>=4: self.check_state(); return
        raise Stop('No fresh feedback for both head joints.')
    def prepare(self):
        self.check_controller(); self.wait_feedback()
        self.graph(False)
        print('Controller verified: [Yaw, Pitch] radians; actual:', self.describe())
        print('Check mechanical support, clear head travel, cable slack, real feedback, fixed board/base/lift/arms, emergency stop accessible.')
        print('Disable VR/other head motion sources. This script is NOT collision avoidance or an emergency stop.')
        if input('Type ARM to enable single-pose motion: ').strip()!='ARM': raise Stop('Not armed; no movement.')
        self.pub=self.create_publisher(Float64MultiArray,TOPIC,1)
        self.command_sub=self.create_subscription(Float64MultiArray,TOPIC,self.on_command,QoSProfile(depth=20,reliability=ReliabilityPolicy.BEST_EFFORT))
        end=time.monotonic()+4
        while time.monotonic()<end:
            self.spin(.05)
            try: self.graph(); break
            except Stop as e: last=e
        else: raise last
        self.monitor=True
        self.check_controller(); self.graph(); self.check_state()
    def describe(self):
        if self.q is None: return 'unknown'
        y,p=degrees(self.q); return f'Pitch {p:+.2f} deg, Yaw {y:+.2f} deg'
    def send(self,q):
        if not within(q): raise Stop('Command outside conservative envelope.')
        self.graph(); self.check_state()
        msg=Float64MultiArray(); msg.data=list(q)
        self.pending_commands.append((time.monotonic(),tuple(q)))
        self.pub.publish(msg)
    def move(self,idx):
        p,y=plan[idx]; target=(math.radians(y),math.radians(p))
        self.check_controller(); self.graph(); self.check_state()
        # Always start from actual joint feedback, never from the previous requested target.
        cmd=self.q; step=math.radians(a.speed)/RATE
        deadline=time.monotonic()+distance(cmd,target)/math.radians(a.speed)+20.
        print(f'Moving to {idx+1}/{len(plan)}: Pitch {p:+} deg, Yaw {y:+} deg; Q/Esc abort.')
        next_graph=0.; stable_since=None; last_print=0.
        while rclpy.ok():
            tick=time.monotonic()
            if tick>deadline: raise Stop('Motion/settling timeout; no next pose.')
            while select.select([sys.stdin],[],[],0)[0]:
                key=read_key()
                if key in ('q','Q','esc'): raise Stop('Operator aborted during motion.')
            self.spin(0.); self.check_state()
            if tick>=next_graph: self.graph(); next_graph=tick+.25
            if distance(self.q,cmd)>MAX_LAG: raise Stop('Tracking deviation exceeds 2 deg; stop sending new setpoints.')
            new=tuple(c+max(-step,min(step,t-c)) for c,t in zip(cmd,target))
            if distance(cmd,new)>1e-10: self.send(new); cmd=new
            if distance(cmd,target)<1e-8 and distance(self.q,target)<=TOL:
                if stable_since is None: stable_since=tick
                recent=[q for ts,q in self.samples if ts>=tick-.5]
                stable=len(recent)>=4 and all(max(q[j] for q in recent)-min(q[j] for q in recent)<=SPREAD for j in range(2))
                if not stable: stable_since=tick
                if stable and tick-stable_since>=1.5:
                    print('\n[READY] Actual '+self.describe()+'; stable >=1.5 s. Capture this group in calibration terminal.')
                    termios.tcflush(sys.stdin,termios.TCIFLUSH)
                    return
            else: stable_since=None
            if tick-last_print>1.0:
                print('  actual '+self.describe()); last_print=tick
            # Drain feedback/command callbacks during the remainder of the tick.
            end=tick+1./RATE
            while time.monotonic()<end: self.spin(min(.01,max(0.,end-time.monotonic())))
        raise Stop('ROS shutdown.')

def read_key():
    # Read bytes directly so buffered text I/O cannot swallow arrow escape sequences.
    b=os.read(sys.stdin.fileno(),1)
    if b==b'\x1b':
        rest=b''
        for _ in range(2):
            if select.select([sys.stdin],[],[],.06)[0]: rest+=os.read(sys.stdin.fileno(),1)
            else: break
        return {b'[A':'up',b'[B':'down',b'OA':'up',b'OB':'down'}.get(rest,'esc')
    if b in (b'\r',b'\n'): return 'enter'
    if not b: return 'q'
    return b.decode(errors='ignore')

rclpy.init(); node=None; old=None; code=0
try:
    node=Controller(); table(); node.prepare()
    old=termios.tcgetattr(sys.stdin); tty.setcbreak(sys.stdin.fileno())
    idx=None  # first movement selects --start
    print('Enter/Down: next | Up: previous | R: repeat | Q/Esc: exit. No automatic motion.')
    print(f'First Enter selects group {a.start}.')
    next_graph=0.
    while rclpy.ok():
        node.spin(.05); node.check_state()
        if time.monotonic()>=next_graph:
            node.graph(); next_graph=time.monotonic()+.25
        if not select.select([sys.stdin],[],[],0)[0]: continue
        k=read_key()
        if k in ('q','Q','esc'): break
        if k in ('enter','down'): nxt=a.start-1 if idx is None else idx+1
        elif k=='up': nxt=a.start-1 if idx is None else max(0,idx-1)
        elif k in ('r','R'): nxt=a.start-1 if idx is None else idx
        else: continue
        if not 0<=nxt<len(plan): print('End of plan; Q exits or Up returns to previous.'); continue
        node.move(nxt); idx=nxt
        print('After this group is SAVED and manually accepted by the hand-eye wizard, press Enter/Down for next; R repeats; Up returns.')
except (Stop,KeyboardInterrupt) as e:
    print('\n[STOP] '+(str(e) or 'Operator interrupted')+' No further setpoints will be published.',file=sys.stderr); code=1
except Exception as e:
    print('\n[ERROR] '+repr(e),file=sys.stderr); code=1
finally:
    if old is not None: termios.tcsetattr(sys.stdin,termios.TCSADRAIN,old)
    if node is not None: node.destroy_node()
    if rclpy.ok(): rclpy.shutdown()
    print('Exited. Controller may retain last setpoint; no automatic home or motor disable. Use robot emergency stop if unsafe.')
sys.exit(code)
PY
