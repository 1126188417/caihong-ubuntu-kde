"""Temporary Caihong UCM trial for a GNOME user session. No root."""
import hashlib, json, os, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path
BASE = 'https://raw.githubusercontent.com/Osilvfe/caihong-linux-rootfs/29f192c32fbde4774d870e6bba011828c76d5d8b/rootfs/archlinuxarm/usr/share/alsa/ucm2/'
HIFI = 'Qualcomm/sm8650/Caihong/HiFi.conf'
CARD = 'conf.d/sm8650/SM8650-MTP.conf'
SRC = Path('/usr/share/alsa/ucm2')
AMP = [f'Amp{i} PCM Playback Volume' for i in (0,1,2,3,5,6)]
def run(*args, **env):
    return subprocess.check_output(args, env={**os.environ,'LC_ALL':'C',**env}, timeout=45, text=True)
def check(ok, reason):
    if not ok:
        raise RuntimeError(reason)
def fetch(path, digest):
    raw = subprocess.check_output(['curl','-fsSL','--proto','=https','--proto-redir','=https',
        '--max-time','30','--retry','1',BASE+path],timeout=70)
    check(hashlib.sha256(raw).hexdigest()==digest,'SHA256 '+path)
    return raw.decode()
def control(n):
    for attempt in range(2):
        try:
            info=run('amixer','-D','hw:0','cget',"name='"+n+"'")
            check("name='"+n+"'" in info,n+' 返回名称异常')
            return info
        except subprocess.CalledProcessError:
            if attempt:
                raise RuntimeError('无法读取 SM8650-MTP 控件 '+n)
            time.sleep(.2)
def inspect_controls(hifi):
    names=set(re.findall("name='([^']+)'",hifi))
    check(len(names)==26 and set(AMP)<=names,'UCM 控件清单不匹配')
    for n in sorted(names):
        info=control(n)
        if n in AMP:
            check('min=0,max=360,' in info and 'min=-90.00dB,step=0.25dB' in info,n)
    return names
def prepare(dest):
    card=fetch(CARD,'6b0c255b04e51e4e6e9ac2e9eb397138b9f5e732ef95ca08fee60fe49d7a098a')
    hifi=fetch(HIFI,'ed28c16b473cf2a566b213e71556e28ef56cd7f8e9214f8fe4d7258bb6f0bbad')
    names=inspect_controls(hifi)
    check(hifi.count("Volume' 360")==6,'amp count')
    hifi=hifi.replace("Volume' 360","Volume' 240")
    shutil.copytree(SRC,dest,symlinks=True)
    for path,data in ((CARD,card),(HIFI,hifi)):
        p=dest/path
        check(p.parent.resolve().is_relative_to(dest.resolve()),'unexpected link')
        p.parent.mkdir(parents=True,exist_ok=True)
        if p.is_symlink() or p.exists():
            p.unlink()
        with p.open('x') as f:
            f.write(data)
    verbs=run('alsaucm','-c','hw:0','list','_verbs',ALSA_CONFIG_UCM2=str(dest))
    check('Caihong microphones and speakers' in verbs,'UCM 未载入 '+verbs)
    print('UCM OK | controls',len(names),'| amp 240/360')
def refresh():
    run('systemctl','--user','daemon-reload')
    run('systemctl','--user','restart','wireplumber.service')
def nodes():
    result=[]
    for obj in json.loads(run('pw-dump')):
        if obj.get('type')!='PipeWire:Interface:Node':
            continue
        p=obj.get('info',{}).get('props',{})
        name=p.get('node.name','')
        if name.startswith(('alsa_output.','alsa_input.')) and p.get('media.class') in ('Audio/Sink','Audio/Source'):
            result.append((p['media.class'],obj['id'],name))
    return result
def main():
    check(os.getuid()!=0,'不要用 sudo')
    rt=Path(os.environ['XDG_RUNTIME_DIR'])
    check(str(rt)==f'/run/user/{os.getuid()}' and rt.stat().st_uid==os.getuid(),'runtime dir')
    drop=rt/'systemd/user/wireplumber.service.d/95-caihong-trial.conf'
    if sys.argv[1:]==['undo']:
        if drop.exists():
            check(drop.read_text().startswith('# caihong-audio-v1\n'),'未知配置')
            drop.unlink()
        refresh()
        print('已撤销临时 UCM 配置')
        return
    check(len(sys.argv)==1 and not drop.exists(),'已有测试或参数错误，请先 undo')
    check('SM8650-MTP' in Path('/proc/asound/cards').read_text() and
          b'oneplus,caihong' in Path('/proc/device-tree/compatible').read_bytes().split(b'\0'),'机型或声卡不符')
    check(not nodes(),'已存在真实 ALSA 节点，停止以免影响已工作的设备')
    dest=Path(tempfile.mkdtemp(prefix='caihong-audio-',dir=rt))/'ucm2'
    prepare(dest)
    drop.parent.mkdir(parents=True,exist_ok=True)
    with drop.open('x') as f:
        f.write(f'# caihong-audio-v1\n[Service]\nEnvironment=ALSA_CONFIG_UCM2={dest}\n')
    try:
        refresh()
        for _ in range(12):
            time.sleep(1)
            found=nodes()
            if any(t=='Audio/Sink' for t,i,n in found):
                break
        print('ALSA',found)
        check(sum(t=='Audio/Sink' for t,i,n in found)==1,'未找到唯一扬声器输出')
        sink=next(str(i) for t,i,n in found if t=='Audio/Sink')
        run('wpctl','set-volume',sink,'0.10')
        print('AUDIO TRIAL READY | 输出音量 10% | 未播放测试音')
    except BaseException:
        drop.unlink(missing_ok=True)
        refresh()
        print('已撤销临时 UCM 配置')
        raise
if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        sys.exit('STOP '+str(exc))
