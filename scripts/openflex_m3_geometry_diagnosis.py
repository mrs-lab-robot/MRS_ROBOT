#!/usr/bin/env python3
"""Read-only OpenFlex 54e373d M3 diagnostic. No ROS, no writes to calibration.
Run from ~/openflex_all with /usr/bin/python3 -B -u. --self-test needs only numpy/scipy/cv2.
"""
import argparse, hashlib, itertools, json, subprocess, sys
from pathlib import Path
import cv2
import numpy as np
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation as Rot

P='openarmx_head_pitch_joint'; Q='openarmx_head_yaw_joint'
BASE='54e373db91ac4916d28281c7f5cc421eacd411ac'
REL='openflex_ws/src/openflex_head/openarmx_head_visio_h264/scripts/calibration'
URDF='openflex_ws/src/openflex_integrated/openarmx_integrated_description/urdf/openarmx_integrated_robot.urdf.xacro'

def rigid(R,t):
    a=np.eye(4); a[:3,:3]=R; a[:3,3]=t; return a

def inv(a): return rigid(a[:3,:3].T,-a[:3,:3].T@a[:3,3])
def pack(a): return np.r_[Rot.from_matrix(a[:3,:3]).as_rotvec(),a[:3,3]]
def unpack(v): return rigid(Rot.from_rotvec(v[:3]).as_matrix(),v[3:6])
def deg(R): return np.rad2deg(Rot.from_matrix(R).magnitude())
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def rms(x): return float(np.sqrt(np.mean(np.square(x))))
def emit(label,d): print(label, json.dumps(d,ensure_ascii=False,allow_nan=False),flush=True)

class Problem:
    def __init__(self,obj,m,O1,O2):
        self.obj=np.ascontiguousarray(obj,dtype=np.float64); self.pts=self.obj.reshape(-1,3)
        self.m=m; self.O1=O1; self.O2=O2
        self.S=rigid(m['R'],np.asarray(m['T']).ravel())
    def fk(self,q,tilt,d):
        T=self.O2.copy(); T[:3,:3]=Rot.from_rotvec([0,np.deg2rad(tilt),0]).as_matrix()@T[:3,:3]; T[1,3]+=d/1000
        return self.O1@rigid(Rot.from_rotvec([q[0],0,0]).as_matrix(),np.zeros(3))@T@rigid(Rot.from_rotvec([0,0,q[1]]).as_matrix(),np.zeros(3))
    def project(self,T,K,D):
        return cv2.fisheye.projectPoints(self.obj,Rot.from_matrix(T[:3,:3]).as_rotvec(),T[:3,3].reshape(3,1).copy(),K,D)[0].reshape(-1,2)
    def pix(self,C,corners):
        return np.stack([self.project(T,self.m['K'+str(i)],self.m['D'+str(i)])-u.reshape(-1,2) for i,T,u in [(1,C,corners[0]),(2,self.S@C,corners[1])]])
    def check_depth(self,C):
        for T in (C,self.S@C):
            if np.min((self.pts@T[:3,:3].T+T[:3,3])[:,2])<=0: raise ValueError('Nonpositive board depth')
    def refine(self,C,corners):
        fit=least_squares(lambda p:self.pix(unpack(p),corners).ravel(),pack(C),x_scale='jac',max_nfev=100,ftol=1e-10)
        if not fit.success: raise RuntimeError(fit.message)
        C=unpack(fit.x); self.check_depth(C); return C
    def residual(self,row,X,Y,tilt,d):
        G=self.fk(row['q'],tilt,d); C=row['C']; est=G@X@C; pred=inv(G@X)@Y
        pix=self.pix(pred,row['corners']); dt=est[:3,3]-Y[:3,3]
        dr=Rot.from_matrix(Y[:3,:3].T@est[:3,:3]).as_rotvec()
        # Exactly the previous M3 block normalization (144 point observations).
        return np.r_[pix.ravel()/(2*np.sqrt(pix.size/2)),dt/.003,dr/np.deg2rad(.5)]
    def fit(self,rows,X,Y,tilt0=0,d0=0,fixed=None,robust=False,bound=10):
        # degrees and 5 mm units, matching original M3 scaling.
        z0=np.r_[pack(X),pack(Y),tilt0] if fixed is not None else np.r_[pack(X),pack(Y),tilt0,d0/5]
        lb=np.r_[np.full(12,-np.inf),-2.] if fixed is not None else np.r_[np.full(12,-np.inf),-2.,-bound/5]
        ub=np.r_[np.full(12,np.inf),2.] if fixed is not None else np.r_[np.full(12,np.inf),2.,bound/5]
        def decode(z): return unpack(z[:6]),unpack(z[6:12]),z[12],fixed if fixed is not None else z[13]*5
        def fun(z):
            args=decode(z); blocks=[]
            for r in rows:
                v=self.residual(r,*args)
                if robust:
                    # Huber on per-pose normalized vector norm; threshold 2 is exploratory.
                    n=np.linalg.norm(v)
                    if n>2: v=v*np.sqrt((4*n-4)/(n*n))
                blocks.append(v)
            return np.concatenate(blocks)
        f=least_squares(fun,z0,bounds=(lb,ub),x_scale='jac',max_nfev=200,ftol=1e-9,xtol=1e-9,gtol=1e-8)
        args=decode(f.x)
        if not f.success: raise RuntimeError(f.message)
        for r in rows:self.check_depth(inv(self.fk(r['q'],args[2],args[3])@args[0])@args[1])
        return args,{'cost':float(f.cost),'nfev':int(f.nfev),'active_bounds':f.active_mask.tolist()}
    def evaluate(self,rows,params,detail=False):
        X,Y,tilt,d=params; out=[]
        for r in rows:
            G=self.fk(r['q'],tilt,d); C=r['C']; est=G@X@C; pred=inv(G@X)@Y; self.check_depth(pred)
            v=(est[:3,3]-Y[:3,3])*1000
            vc=(C[:3,3]-pred[:3,3])*1000
            pc=self.pts.mean(axis=0); center=(est[:3,:3]@pc+est[:3,3]-Y[:3,:3]@pc-Y[:3,3])*1000
            pix=self.pix(pred,r['corners']); pe=np.sqrt(np.mean(np.sum(pix**2,axis=2),axis=1))
            e={'id':r['id'],'pitch_deg':float(np.rad2deg(r['q'][0])),'yaw_deg':float(np.rad2deg(r['q'][1])),'elapsed_s':r.get('elapsed',0),'t_mm':float(np.linalg.norm(v)),'r_deg':float(deg(Y[:3,:3].T@est[:3,:3])),'px':float(max(pe)),'d_base_mm':v.tolist(),'d_camera_mm':vc.tolist(),'center_residual_mm':float(np.linalg.norm(center)),'pixel_mean_LR':pix.mean(axis=1).tolist()}
            out.append(e)
            if detail:emit('POSE',e)
        return {'translation_rms_mm':rms([x['t_mm'] for x in out]),'rotation_rms_deg':rms([x['r_deg'] for x in out]),'p95_reprojection_px':float(np.percentile([x['px'] for x in out],95)),'centroid_translation_rms_mm':rms([x['center_residual_mm'] for x in out]),'signed_base_mean_mm':np.mean([x['d_base_mm'] for x in out],axis=0).tolist()},out

def report(p,name,params,meta,tr,va,detail=False):
    X,Y,tilt,d=params; emit('MODEL '+name,dict(meta,tilt_deg=float(tilt),d_mm=float(d),X_mm=(X[:3,3]*1000).tolist(),X=X.tolist()))
    for label,rows in [('TRAIN',tr),('DEV',va)]:
        print(name,label,flush=True); stats,_=p.evaluate(rows,params,detail); emit('METRICS',stats)

def screw_check(p,rows):
    # For a pure revolute motion, relative camera transform is conjugate to
    # joint rotation; its translation along its own rotation axis is zero.
    for j in (0,1):
        results=[]
        for a,b in itertools.combinations(rows,2):
            delta=np.rad2deg(b['q']-a['q'])
            if abs(delta[1-j])>.3 or abs(delta[j])<5:continue
            M=b['C']@inv(a['C']); w=Rot.from_matrix(M[:3,:3]).as_rotvec(); norm=np.linalg.norm(w)
            if norm<1e-8:continue
            s=float((w/norm)@M[:3,3]*1000)
            results.append((abs(s),a['id'],b['id'],s))
        if results:emit('SCREW '+('PITCH' if j==0 else 'YAW'),{'pairs':len(results),'axial_rms_mm':rms([r[3] for r in results]),'p95_abs_mm':float(np.percentile([r[0] for r in results],95)),'largest':sorted(results,reverse=True)[:5]})

def self_test():
    obj=np.zeros((1,72,3));obj[0,:,:2]=np.mgrid[:9,:8].T.reshape(-1,2)*.02
    K=np.array([[600.,0,960],[0,600,540],[0,0,1.]])
    m=dict(K1=K,K2=K,D1=np.zeros((4,1)),D2=np.zeros((4,1)),R=np.eye(3),T=np.array([[-.081],[0],[0]]))
    p=Problem(obj,m,np.eye(4),rigid(np.eye(3),np.array([0,-.0026,.0677])))
    X=rigid(np.eye(3),np.array([0,.03,.05]));Y=rigid(np.eye(3),np.array([-.06,-.07,.7]));rows=[]
    for i,(pitch,yaw) in enumerate(itertools.product([-20,-10,0,10,20],[-30,0,30])):
        q=np.deg2rad([pitch,yaw]); C=inv(p.fk(q,1.2,7)@X)@Y
        rows.append(dict(id=str(i),q=q,C=C,corners=[p.project(C,K,m['D1']),p.project(p.S@C,K,m['D2'])]))
    args,meta=p.fit(rows,X,Y);stats,_=p.evaluate(rows,args)
    assert abs(args[2]-1.2)<1e-4 and abs(args[3]-7)<1e-3 and stats['p95_reprojection_px']<1e-5,(args[2:],stats)
    args2,_=p.fit(rows,X,Y,fixed=7);assert abs(args2[2]-1.2)<1e-4
    args3,_=p.fit(rows,X,Y,robust=True);assert abs(args3[3]-7)<1e-3
    print('SELF TEST PASS: synthetic 1.2 deg / 7 mm recovered, fixed and robust fits passed.')

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--self-test',action='store_true');ap.add_argument('--root',type=Path,default=Path.cwd());ap.add_argument('--skip-cv',action='store_true');a=ap.parse_args()
    if a.self_test:return self_test()
    root=a.root.resolve();sys.path.insert(0,str(root/REL));import head_handeye_calibration as he
    from head_fisheye_calibration import validated_parameters,object_points,calibration_digest
    if subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()!=BASE:raise SystemExit('Wrong Git HEAD')
    if subprocess.call(['git','diff','--quiet','HEAD','--',REL,URDF],cwd=root):raise SystemExit('Tracked calibration source or URDF changed')
    stereo=root/'.runtime/head-calibration/openflex-20mm-03-immersive-v1'; path=stereo/'handeye/head-immersive-01'
    meta=json.loads((path/'session.json').read_text()); sol=json.loads((path/'handeye.json').read_text())
    if sha(root/URDF)!=meta['urdf_sha256'] or calibration_digest(stereo)!=meta['calibration_sha256']:raise ValueError('URDF or stereo hash mismatch')
    expected={'train':sol['training_manifest_sha256'],'validation':json.loads((path/'handeye-validation.json').read_text())['validation_manifest_sha256']}
    for k,v in expected.items():
        if sha(path/k/'pairs.jsonl')!=v:raise ValueError('Manifest changed: '+k)
    cal,m=validated_parameters(stereo);m['_immersive_profile']=True;chain=meta['chain'];O1,O2=[np.asarray(x['origin']) for x in chain]
    assert [x['name'] for x in chain]==[P,Q] and np.allclose(chain[0]['axis'],[1,0,0]) and np.allclose(chain[1]['axis'],[0,0,1]) and np.allclose(O1[:3,:3],np.eye(3)) and np.allclose(O2[:3,:3],np.eye(3))
    p=Problem(object_points(cal['config']),m,O1,O2);sets={};refined_train=[];t0=None
    for split,count in [('train',30),('validation',10)]:
        print('Loading',split,flush=True); rec={r['id']:r for r in map(json.loads,(path/split/'pairs.jsonl').read_text().splitlines())};raw=he.load_dataset(path,split,meta,cal['config'],m);sets[split]=[]
        assert len(raw)==count==len(rec)
        for pid,G,C,corners,old in raw:
            r=rec[pid]; q=np.array([r['joints_rad'][P],r['joints_rad'][Q]]);assert np.allclose(p.fk(q,0,0),G,atol=1e-8)
            if t0 is None:t0=r['message_stamp_ns']
            C=p.refine(C,corners); sets[split].append(dict(id=pid,q=q,C=C,corners=corners,elapsed=(r['message_stamp_ns']-t0)/1e9))
            if split=='train':refined_train.append((pid,G,C,corners,old))
    tr,va=sets['train'],sets['validation'];X,Y,info=he.solve_handeye(refined_train,p.obj,m)
    report(p,'M0',(X,Y,0,0),{'method':info['method']},tr,va)
    base,mi=p.fit(tr,X,Y);report(p,'M3_10MM',base,mi,tr,va,True)
    screw_check(p,tr)
    # Profile is exploratory, NOT a mechanical size claim. Only training objective is fit.
    for d in [-10,-5,0,5,10,15,20,25]:
        args,mi=p.fit(tr,base[0],base[1],tilt0=base[2],fixed=d)
        report(p,'PROFILE_FIXED_D_'+str(d),args,mi,tr,va)
    robust,mi=p.fit(tr,base[0],base[1],base[2],base[3],robust=True)
    report(p,'M3_ROBUST_10MM',robust,mi,tr,va,True)
    if not a.skip_cv:
        # Six disjoint training blocks; refit on remaining 25, including initializer.
        for k in range(6):
            held=tr[k*5:k*5+5]; keep=tr[:k*5]+tr[k*5+5:]; ids={r['id'] for r in keep}
            xf,yf,_=he.solve_handeye([r for r in refined_train if r[0] in ids],p.obj,m)
            args,mi=p.fit(keep,xf,yf);st,_=p.evaluate(held,args)
            emit('CV_BLOCK',dict(mi,held=[r['id'] for r in held],tilt_deg=float(args[2]),d_mm=float(args[3]),metrics=st))
    print('DIAGNOSTIC ONLY: No ROS commands. No calibration or URDF files written.')
if __name__=='__main__':main()
