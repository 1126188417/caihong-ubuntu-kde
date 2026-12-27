"""HW15: per-user speaker levels and a bounded GNOME display test."""
from pathlib import Path
import os,sys,subprocess as sp,hashlib,time,re,tempfile,json
def run(*args):
    return sp.check_output(args,timeout=10,text=True,env={**os.environ,'LC_ALL':'C'}).strip()
def check(b,msg):
    if not b: raise ValueError(msg)
def sink():
    for n in json.loads(run('pw-dump')):
        if n.get('type')!='PipeWire:Interface:Node': continue
        p=n.get('info',{}).get('props',{})
        if p.get('node.name')=='alsa_output.platform-sound.HiFi__Speaker__sink' and p.get('media.class')=='Audio/Sink':
            return str(n['id'])
    raise ValueError('HW14 speaker missing')
def gain(i):
    x=run('amixer','-D','hw:0','cget',f"name=Amp{i} PCM Playback Volume")
    check('min=0,max=360,' in x and 'min=-90.00dB,step=0.25dB' in x,'scale')
    return int(re.search(r': values=(\d+)',x)[1])
def write(p,b):
    with tempfile.NamedTemporaryFile(dir=p.parent,delete=False) as f:
        f.write(b)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name,p)
def profile(data,v):
    original=data.replace(b"Volume' 288",b"Volume' 240")
    check(hashlib.sha256(original).hexdigest()=='e9ea070f8e851958ecc3e2ad6fb0df9f26ba76d73e9b368d0233e8b0a2aeaa85','unknown HiFi')
    check(v in (240,288),'level')
    return original.replace(b"Volume' 240",f"Volume' {v}".encode())
def audio(v):
    home=Path.home()
    drop=home/'.config/systemd/user/wireplumber.service.d/95-caihong-hw14.conf'
    root=Path(drop.read_text().strip().split('ALSA_CONFIG_UCM2=')[-1])
    p=(root/'Qualcomm/sm8650/Caihong/HiFi.conf').resolve()
    check(p.is_relative_to((home/'.local/share/caihong-hw14').resolve()),'path')
    old=p.read_bytes()
    new=profile(old,v)
    amps=[0,1,2,3,5,6]
    before=[gain(i) for i in amps]
    print('Amp 0 1 2 3 5 6 before',before)
    run('wpctl','set-volume',sink(),'0.25')
    restart=('systemctl','--user','restart','wireplumber')
    try:
        if old!=new:write(p,new)
        run(*restart)
        time.sleep(4)
        s=sink()
        run('wpctl','set-volume',s,'0.25')
        after=[gain(i) for i in amps]
        print('after',after,run('wpctl','get-volume',s))
        check(all(x in (0,v) for x in after),'unexpected gain')
        print('UCM saved',v,'| zero may mean idle, check with playing audio')
    except BaseException:
        write(p,old)
        print('restored previous profile')
        run(*restart)
        raise
D='org.gnome.Mutter.DisplayConfig'
prop=[D,'/org/gnome/Mutter/DisplayConfig',D,'PowerSaveMode']
def power():
    print('sleep',Path('/sys/power/mem_sleep').read_text().strip())
    print('GNOME key',run('gsettings','get','org.gnome.settings-daemon.plugins.power','power-button-action'))
    for field in ('HandlePowerKey','HandleLidSwitch','LidClosed'):
        try: print(field,run('busctl','get-property','org.freedesktop.login1','/org/freedesktop/login1','org.freedesktop.login1.Manager',field))
        except sp.CalledProcessError:pass
    for p in Path('/sys/class/input').glob('event*/device/capabilities/sw'):
        if int(p.read_text().split()[-1],16)&1:print('Lid',p.parents[2].name,(p.parents[1]/'name').read_text().strip())
    get=('busctl','--user','get-property',*prop)
    on=('busctl','--user','set-property',*prop,'i','0')
    check(run(*get)=='i 0','screen inactive')
    print('Screen off 4s',flush=True)
    run('systemd-run','--user','--on-active=9s','--timer-property=AccuracySec=100ms','/usr/bin/busctl',*on[1:])
    try:
        run(*on[:-1],'3')
        time.sleep(4)
        print('during',run(*get))
    finally:run(*on)
    print('restored',run(*get))
if __name__=='__main__':
    try:
        check(os.getuid()!=0 and b'oneplus,caihong' in Path('/proc/device-tree/compatible').read_bytes().split(bytes(1)),'device/user')
        mode=sys.argv[1:]
        if mode==['check']:print('Amp 0 1 2 3 5 6', [gain(i) for i in (0,1,2,3,5,6)],run('wpctl','get-volume',sink()))
        elif mode==['undo']:audio(240)
        elif mode==['power']:power()
        elif mode==['volume']:audio(288)
        else:sys.exit('volume | check | undo | power')
    except Exception as e:sys.exit('STOP '+str(e))
