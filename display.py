"""Caihong HW17 screen blanking only, no suspension, unlocking or GPT writes."""
import os,sys,time,subprocess as sp,socket,stat,signal
from pathlib import Path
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

print('READY',flush=True)
while True:
    for fd in select.select([0,*fds],[],[])[0]:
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
SOCK='caihong17.socket'
UNIT='caihong17-display.service'
ADDR='/run/caihong17.sock'
SYS=Path('/etc/systemd/system')
LIB=Path('/usr/local/sbin')
USER=Path.home()/'.config/systemd/user'/UNIT
SOCKET="""[Unit]
Description=Caihong lid and power events

[Socket]
ListenStream=/run/caihong17.sock
SocketUser=alarm
SocketMode=0600
Accept=yes
MaxConnections=2
RemoveOnStop=yes

[Install]
WantedBy=sockets.target
"""
SERVER="""[Unit]
Description=Caihong event relay

[Service]
ExecStart=/usr/bin/systemd-inhibit --what=handle-lid-switch --mode=block --who=caihong17 --why=ScreenOnly /usr/bin/python3 -I -S /usr/local/sbin/caihong17-reader.py
StandardInput=socket
StandardOutput=socket
StandardError=journal
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
CapabilityBoundingSet=
RestrictAddressFamilies=AF_UNIX
TimeoutStopSec=3
"""
CLIENT="""[Unit]
Description=Caihong short press and lid display control
PartOf=graphical-session.target
StartLimitIntervalSec=90
StartLimitBurst=5

[Service]
Type=notify
ExecStart=/usr/bin/python3 -I -S /usr/local/sbin/caihong17-display.py
TimeoutStartSec=18
TimeoutStopSec=6
Restart=on-failure
RestartSec=5
NoNewPrivileges=yes

[Install]
WantedBy=graphical-session.target
"""
def respond(event,off,lid):
    if event=='CLOSE':return True,True
    if event=='OPEN':return False,False
    check(event=='KEY','unknown input')
    return lid or not off,lid
def display():
    def stop(*args):raise SystemExit
    signal.signal(signal.SIGTERM,stop)
    for i in range(10):
        try:
            if mode() in ('i 0','i 3'):break
        except sp.CalledProcessError:pass
        time.sleep(1)
    check(run('busctl','get-property','org.freedesktop.login1','/org/freedesktop/login1','org.freedesktop.login1.Manager','HandlePowerKey')=='s "ignore"','logind key')
    check(run('gsettings','get','org.gnome.settings-daemon.plugins.power','power-button-action')=="'nothing'",'GNOME key')
    check(mode() in ('i 0','i 3'),'display unavailable')
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as c:
        c.connect(ADDR)
        with c.makefile('r') as f:
            check(f.readline().strip()=='READY','reader failed')
            with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as n:
                n.sendto(b'READY=1',os.environ['NOTIFY_SOCKET'].replace('@',chr(0),1) if os.environ['NOTIFY_SOCKET'].startswith('@') else os.environ['NOTIFY_SOCKET'])
            print('READY',flush=True)
            off=lid=False
            last=-10
            try:
                for line in f:
                    event=line.strip()
                    now=time.monotonic()
                    if event=='KEY':
                        if now-last<.45:continue
                        last=now
                    actual=mode()
                    check(actual in ('i 0','i 3'),'unexpected screen state')
                    off,lid=respond(event,actual=='i 3',lid)
                    run(*(ON[:-1]+['3' if off else '0']))
                    print(event,'OFF' if off else 'ON',flush=True)
                raise RuntimeError('relay exited')
            finally:
                if off:run(*ON)
def write_new(p,data):
    with p.open('x') as f:f.write(data)
    p.chmod(0o644)
def admin(remove):
    check(os.getuid()==0 and os.environ.get('SUDO_USER')=='alarm','sudo user')
    own=Path(__file__).read_text()
    files={LIB/'caihong17-reader.py':READER,LIB/'caihong17-display.py':own,SYS/'caihong17@.service':SERVER,SYS/SOCK:SOCKET}
    for d in [SYS,LIB]:
        for p in [d,*d.parents]:
            x=p.lstat()
            check(stat.S_ISDIR(x.st_mode) and x.st_uid==0 and not x.st_mode&0o022,'unsafe '+str(p))
    for p,data in files.items():
        if os.path.lexists(p):
            check(not p.is_symlink() and p.stat().st_uid==0 and not p.stat().st_mode&0o022 and p.is_file() and p.read_text()==data,'conflict '+str(p))
    if remove:
        if (SYS/SOCK).exists():run('systemctl','disable','--now',SOCK)
        for p in files:p.unlink(missing_ok=True)
        run('systemctl','daemon-reload')
        return
    for p,data in files.items():
        if not p.exists():write_new(p,data)
    run('systemctl','daemon-reload')
    run('systemctl','enable','--now',SOCK)
def main():
    args=sys.argv[1:]
    if args in (['--setup'],['--remove']):return admin(args==['--remove'])
    check(os.getuid()!=0,'不用 sudo 运行')
    if Path(__file__)==LIB/'caihong17-display.py':return display()
    check(args in ([],['undo']),'arguments')
    check(Path.home()==Path('/home/alarm'),'user')
    if os.path.lexists(USER):check(not USER.is_symlink() and USER.read_text()==CLIENT,'user unit conflict')
    ctl=['systemctl','--user']
    sudo=['sudo','/usr/bin/python3','-I','-S',str(Path(__file__).resolve())]
    if args:
        if USER.exists():
            sp.run(ctl+['disable','--now',UNIT],check=True,timeout=20)
            USER.unlink()
            run(*ctl,'daemon-reload')
        sp.run(sudo+['--remove'],check=True)
        print('HW17 removed')
        return
    preflight()
    check(run(*ctl,'is-active','graphical-session.target')=='active','no graphical session')
    sp.run(sudo+['--setup'],check=True)
    USER.parent.mkdir(parents=True,exist_ok=True)
    if not USER.exists():write_new(USER,CLIENT)
    try:
        run(*ctl,'daemon-reload')
        sp.run(ctl+['start',UNIT],check=True,timeout=25)
        check(run(*ctl,'is-active',UNIT)=='active','not active')
        run(*ctl,'enable',UNIT)
    except BaseException:
        sp.run(ctl+['disable','--now',UNIT],timeout=15)
        sp.run(['journalctl','--user','-u',UNIT,'-n','10','--no-pager'])
        raise
    print('HW17 ACTIVE | 电源键及合盖熄屏 | 未启用睡眠 | 未锁屏')
if __name__=='__main__':
    try:main()
    except Exception as e:sys.exit('STOP '+str(e))
