"""OnePlus caihong Ubuntu 26.04. Run as desktop user, never as root."""
import functools,re,hashlib,math,os,select,shutil,struct,subprocess as sp,sys,tempfile,time,wave
from pathlib import Path

def run(*args):
    return sp.check_output(args,timeout=12,text=True,env=dict(os.environ,LC_ALL='C')).strip()

def need(ok,msg):
    if not ok: raise RuntimeError(msg)

def ask(msg):
    need(input(msg+' [y/N] ').strip().lower()=='y','取消')

def digest(b):
    return hashlib.sha256(b).hexdigest()

def fonts():
    print('显示测试  ✅  ✔  ✓  🔴  🟠  🟡  🟢')
    for cp in ['2705','2714','2713','1f534','1f7e0','1f7e1','1f7e2']:
        names=run('fc-list',':charset='+cp,'family').splitlines()
        print(cp,next((n for n in names if 'Noto Color Emoji' in n),names[0] if names else 'MISSING'))

BASE='https://raw.githubusercontent.com/Osilvfe/caihong-linux-rootfs/29f192c32fbde4774d870e6bba011828c76d5d8b/'
BTHASH='c26b340bbc8b617304610c774627ac4879194705eea7a7c7b13e3593903befd9'
BT=Path('/usr/lib/firmware/qca/hmtnv20.bin')
# Root helper accepts bytes only on stdin. It never reads user-selected paths.
HELPER="""
import hashlib,os,stat,sys,tempfile
from pathlib import Path
p=Path('/usr/lib/firmware/qca/hmtnv20.bin')
def require(valid):
    if not valid: sys.exit('STOP firmware guard')
for d in reversed(p.parents):
    s=d.lstat()
    require(stat.S_ISDIR(s.st_mode) and s.st_uid==0 and not s.st_mode & 0o022)
def valid(b):
    return len(b)==9508 and hashlib.sha256(b).hexdigest()==sys.argv[2]
if sys.argv[1]=='undo-bt':
    require(p.is_file() and not p.is_symlink() and valid(p.read_bytes()))
    p.unlink()
else:
    b=sys.stdin.buffer.read(9509)
    require(valid(b))
    require(not any(os.path.lexists(str(p)+ext) for ext in ('','.xz','.zst')))
    with tempfile.NamedTemporaryFile(dir=p.parent) as f:
        f.write(b); f.flush(); os.fchmod(f.fileno(),0o644); os.fsync(f.fileno())
        os.link(f.name,p)
"""
def bt(action):
    need(Path('/lib/firmware').resolve()==Path('/usr/lib/firmware'),'firmware path')
    marker=Path.home()/'.caihong-hmtnv20-v1'
    data=b''
    if action=='bt':
        need(not marker.exists() and not marker.is_symlink(),'已有安装记录')
        need(not any(os.path.lexists(str(BT)+ext) for ext in ('','.xz','.zst')),'已有固件，不覆盖')
        log=run('sudo','dmesg','--color=never')
        need('hci0: setting up wcn7850' in log and 'hmtnv20.bin failed with error -2' in log,'本次启动未确认 WCN7850 缺失 hmtnv20.bin')
        data=sp.check_output(['curl','-fsSL','--proto','=https','--proto-redir','=https','--max-time','60','--retry','1',BASE+'firmware/qca/hmtnv20.bin'],timeout=130)
        need(len(data)==9508 and digest(data)==BTHASH,'蓝牙文件校验失败')
        ask('文件已校验。仅新增 '+str(BT)+'，可能改变蓝牙地址或需重新配对。继续？')
    else:
        need(marker.is_file() and not marker.is_symlink() and marker.read_text()==BTHASH,'没有安装记录')
        ask('只删除本轮安装且摘要匹配的蓝牙文件？')
    sp.run(['sudo','/usr/bin/python3','-I','-S','-c',HELPER,action,BTHASH],input=data,check=True)
    if action=='bt':
        need(digest(BT.read_bytes())==BTHASH,'安装后校验失败')
        with marker.open('x') as f: f.write(BTHASH)
    else: marker.unlink()
    print(action,'OK | 下次正常重启后验证，未自动重启')
def btcheck():
    print('BT file:', 'verified' if BT.is_file() and digest(BT.read_bytes())==BTHASH else 'missing/different')
    print('\n'.join(l for l in run('sudo','dmesg','--color=never').splitlines() if 'hmtnv20' in l or 'setting up wcn7850' in l))
    out=run('bluetoothctl','show')
    print('BT powered:', 'Powered: yes' in out,'旧占位地址:', '00:00:00:00:5A:AD' in out)

def audio():
    import runpy
    p=Path(__file__).with_name('audio.py')
    need(digest(p.read_bytes())=='5f4d18dbaf27c92d25b8cce472b450b1619a17be9fed72746d47812d21b90f98','audio.py SHA256')
    a=runpy.run_path(str(p))
    drop=Path(os.environ['XDG_RUNTIME_DIR'])/'systemd/user/wireplumber.service.d/95-caihong-trial.conf'
    need(shutil.which('pw-play'),'需要 pw-play，请安装 pipewire-bin')
    ask('请关闭其他音视频、拔下耳机。临时载入音频配置并播放四秒轻声测试音？')
    if not drop.exists():
        sp.run([sys.executable,'-I',str(p)],check=True)
    need(drop.read_text().startswith('# caihong-audio-v1\n'),'配置不匹配')
    sinks=[(str(i),n) for t,i,n in a['nodes']() if t=='Audio/Sink']
    need(len(sinks)==1 and 'speaker' in sinks[0][1].lower(),'未确认内置 Speaker '+str(sinks))
    i,n=sinks[0]
    for name in a['AMP']:
        info=a['control'](name)
        need(re.search(r'(?m)^\s*: values=(?:240|0)\s*$',info),name+' 未处于预期范围')
    run('wpctl','set-volume',i,'0.30')
    v=run('wpctl','get-volume',i)
    print(n,v,flush=True)
    need('MUTED' not in v and float(v.split()[1])<=0.31,'检查静音或音量')
    with tempfile.TemporaryDirectory() as d:
        path=d+'/tone.wav'
        with wave.open(path,'wb') as w:
            w.setparams((2,2,48000,0,'NONE',''))
            frames=bytearray()
            for k in range(192000):
                val=int(6000*math.sin(2*math.pi*520*k/48000)*min(1,k/2400,(191999-k)/2400))
                frames.extend(struct.pack('<hh',val,val))
            w.writeframes(frames)
        with sp.Popen(['pw-play','--target='+n,path]) as proc:
            try:
                for _ in range(2):
                    time.sleep(1.15)
                    if proc.poll() is not None: break
                    for f in sorted(Path('/proc/asound/card0').glob('pcm*p/sub0/status')):
                        print(f.parent.parent.name,' '.join(f.read_text().splitlines()[:2]))
                    print(a['control']('SECONDARY_TDM_RX_0 Audio Mixer MultiMedia2').splitlines()[-1],flush=True)
                need(proc.wait(timeout=6)==0,'pw-play failed')
            finally:
                if proc.poll() is None: proc.kill()
    print('测试结束，声音是否可听请人工确认。恢复原配置用 python3 -I audio.py undo')

D='org.gnome.Mutter.DisplayConfig'
def screen(mode=None):
    op='get-property' if mode is None else 'set-property'
    return run('busctl','--user',op,D,'/org/gnome/Mutter/DisplayConfig',D,'PowerSaveMode',*(() if mode is None else ('i',str(mode))))
@functools.lru_cache(maxsize=1)
def session():
    found=[]
    for line in run('loginctl','list-sessions','--no-legend','--no-pager').splitlines():
        fields=line.split()
        if len(fields)<2 or fields[1]!=str(os.getuid()): continue
        sid=fields[0]
        try:
            raw=run('loginctl','show-session',sid,'-p','User','-p','Active','-p','Type','-p','Remote','-p','Class','-p','Seat')
        except sp.CalledProcessError:
            continue
        props=dict(x.split('=',1) for x in raw.splitlines() if '=' in x)
        required={'User':str(os.getuid()),'Active':'yes','Type':'wayland','Remote':'no','Class':'user','Seat':'seat0'}
        if required.items()<=props.items(): found.append(sid)
    need(len(found)==1,'未找到唯一的本机活动 Wayland 桌面，请发 loginctl list-sessions 结果')
    print('本机 Wayland 会话',found[0],flush=True)
    return found[0]
def prop(key):
    return run('loginctl','show-session',session(),'-p',key,'--value')
def policy():
    need(run('busctl','get-property','org.freedesktop.login1','/org/freedesktop/login1','org.freedesktop.login1.Manager','HandlePowerKey')=='s "ignore"','logind 短按策略异常')
    need(run('gsettings','get','org.gnome.settings-daemon.plugins.power','power-button-action')=="'nothing'",'请先设置 GNOME 电源键为 nothing')
    need(prop('Active')=='yes' and prop('LockedHint')=='no' and screen()=='i 0','当前会话或屏幕状态异常')
    need(run('gsettings','get','org.gnome.desktop.screensaver','lock-enabled')=='true','需启用锁屏')
def lock():
    run('loginctl','lock-session',session())
    for _ in range(25):
        if prop('LockedHint')=='yes': return
        time.sleep(.2)
    raise RuntimeError('无法确认锁屏，不主动息屏')
def power(key):
    policy()
    if key:
        need('caihong-key-test' in run('systemd-inhibit','--list','--no-pager'),'请按说明使用 systemd-inhibit 保护按键测试')
    watcher=None
    try:
        if key:
            ask('先保存工作。首次按键仍有意外关机风险。准备测试？')
            run('sudo','-v')
            watcher=sp.Popen(['sudo','-n','timeout','65s','journalctl','-b','-u','systemd-logind.service','-f','-n','0','-o','cat','--no-pager','-g','^Power key pressed short[.]$'],stdout=sp.PIPE)
            time.sleep(1)
            need(watcher.poll() is None,'监听启动失败')
            def press(sec):
                until=time.monotonic()+sec
                while time.monotonic()<until:
                    if not select.select([watcher.stdout],[],[],.25)[0]: continue
                    line=watcher.stdout.readline()
                    need(line,'监听已停止')
                    if line.strip()==b'Power key pressed short.': return True
                return False
            print('READY | 30 秒内轻按一次，黑屏后等 3 秒再轻按一次。不要长按。',flush=True)
            need(press(30),'未收到短按日志')
        lock()
        try:
            if screen()=='i 0': screen(3)
            if key: print('第二次短按' if press(15) else '超时自动亮屏')
            else: time.sleep(5)
        finally:
            screen(0)
        print('已请求亮屏，保持锁定，需本人解锁。')
    finally:
        if watcher is not None and watcher.poll() is None:
            watcher.terminate()
            try: watcher.wait(timeout=2)
            except sp.TimeoutExpired: pass

if __name__=='__main__':
    try:
        need(os.getuid()!=0,'不要用 sudo 运行整个脚本')
        need(b'oneplus,caihong' in Path('/proc/device-tree/compatible').read_bytes().split(b'\0'),'机型不符')
        mode=sys.argv[1] if len(sys.argv)==2 else ''
        if mode=='fonts': fonts()
        elif mode in ('bt','undo-bt'): bt(mode)
        elif mode=='btcheck': btcheck()
        elif mode=='audio': audio()
        elif mode in ('lock','key'): power(mode=='key')
        else: sys.exit('fonts | lock | key | audio | bt | btcheck | undo-bt')
    except Exception as exc: sys.exit('STOP '+str(exc))
