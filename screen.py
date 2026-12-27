"""One-minute caihong screen test. No persistent settings or EVIOCGRAB."""
import os, select, subprocess as sp, sys, time
from pathlib import Path

# This fixed subprogram runs under sudo. It emits only power release and lid state.
READER=r'''
import sys,os,select,struct,time
from pathlib import Path
fds={}
for name,kind in [('pmic_pwrkey','key'),('gpio-keys','lid')]:
    nodes=[p for p in Path('/sys/class/input').glob('event*') if (p/'device/name').read_text().strip()==name]
    if len(nodes)!=1:sys.exit('unexpected '+name)
    p=nodes[0]
    if kind=='lid' and not int((p/'device/capabilities/sw').read_text().split()[-1],16)&1:sys.exit('SW_LID missing')
    fd=os.open('/dev/input/'+p.name,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW)
    dev=os.fstat(fd).st_rdev
    if (p/'dev').read_text().strip()!=f'{os.major(dev)}:{os.minor(dev)}':sys.exit('device changed')
    fds[fd]=kind
event=struct.Struct('@llHHi')
end=time.monotonic()+60
print('READY',flush=True)
while time.monotonic()<end:
    for fd in select.select([0,*fds],[],[],.25)[0]:
        if fd==0:sys.exit(0)
        data=os.read(fd,event.size*32)
        if not data:sys.exit('input gone')
        for _,_,typ,code,value in event.iter_unpack(data):
            if fds[fd]=='key' and (typ,code,value)==(1,116,0):print('KEY',flush=True)
            if fds[fd]=='lid' and (typ,code)==(5,0) and value in (0,1):print('CLOSE' if value else 'OPEN',flush=True)
'''
D='org.gnome.Mutter.DisplayConfig'
PROP=[D,'/org/gnome/Mutter/DisplayConfig',D,'PowerSaveMode']
ON=['/usr/bin/busctl','--user','set-property',*PROP,'i','0']
def run(*args):
    return sp.check_output(args,timeout=4,text=True).strip()
def mode():
    return run('busctl','--user','get-property',*PROP)
def check(ok,msg):
    if not ok:raise RuntimeError(msg)
def preflight():
    check(os.getuid()!=0 and os.environ.get('XDG_SESSION_TYPE')=='wayland','请在平板桌面终端运行，不要 sudo')
    check(b'oneplus,caihong' in Path('/proc/device-tree/compatible').read_bytes().split(bytes(1)),'board')
    check(run('busctl','get-property','org.freedesktop.login1','/org/freedesktop/login1','org.freedesktop.login1.Manager','HandlePowerKey')=='s "ignore"','logind key')
    check(run('gsettings','get','org.gnome.settings-daemon.plugins.power','power-button-action')=="'nothing'",'GNOME key')
    check(mode()=='i 0','screen inactive')
def action(event,off):
    if event=='KEY':return not off
    if event=='CLOSE':return True
    if event in ('OPEN','TIMEOUT'):return False
    raise ValueError(event)
def watch(p):
    off=False
    deadline=0
    end=time.monotonic()+65
    try:
        while time.monotonic()<end:
            if off and time.monotonic()>=deadline:event='TIMEOUT'
            else:
                if not select.select([p.stdout],[],[],.2)[0]:continue
                line=p.stdout.readline()
                if not line:break
                event=line.decode().strip()
                if event=='READY':
                    print('READY 60 秒 | 短按两次，间隔 3 秒，再合盖 3 秒打开',flush=True)
                    continue
            new=action(event,off)
            if new and not off:
                run('systemd-run','--user','--quiet','--on-active=12s','--timer-property=AccuracySec=100ms',*ON)
                deadline=time.monotonic()+9
            off=new
            run(*(ON[:-1]+['3' if off else '0']))
            time.sleep(.35)
            print(event,mode(),flush=True)
        check(p.wait(timeout=3)==0,'reader failed')
        print('DONE')
    finally:
        p.stdin.close()
        if off:run(*ON)
def main():
    preflight()
    sp.run(['sudo','-v'],check=True)
    p=sp.Popen(['sudo','-n','/usr/bin/systemd-inhibit','--mode=block','--what=handle-power-key:handle-lid-switch:sleep','--who=caihong-screen-test','--why=60s display test','/usr/bin/python3','-I','-S','-c',READER],stdin=sp.PIPE,stdout=sp.PIPE,bufsize=0)
    watch(p)
if __name__=='__main__':
    try:main()
    except (KeyboardInterrupt,Exception) as e:sys.exit('STOP '+str(e))
