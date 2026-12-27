"""One-shot deep wake probe for caihong HW17. No installation or policy changes."""
import os, sys, socket, select, subprocess as sp, time
from pathlib import Path

D = 'org.gnome.Mutter.DisplayConfig'
PROP = [D, '/org/gnome/Mutter/DisplayConfig', D, 'PowerSaveMode']
ALARM = Path('/sys/class/rtc/rtc0/wakealarm')
STATS = Path('/sys/power/suspend_stats')
SOURCES = '/sys/kernel/debug/wakeup_sources'

def check(ok, why):
    if not ok:
        raise RuntimeError(why)

def run(*args):
    return sp.check_output(args, text=True, timeout=6).strip()

def mode():
    return run('busctl','--user','get-property',*PROP)

def stats():
    return tuple(int((STATS/k).read_text()) for k in ('success','fail'))

def sources():
    out = {}
    for line in run('sudo','-n','/usr/bin/cat',SOURCES).splitlines():
        a = line.split()
        if len(a)>=4 and any(k in a[0] for k in ('pwrkey','gpio-keys','rtc@6100','alarmtimer')):
            out[a[0]] = tuple(map(int,a[2:4]))
    return out

def clock():
    return time.clock_gettime(time.CLOCK_BOOTTIME)-time.monotonic()

def guard():
    check('[deep]' in Path('/sys/power/mem_sleep').read_text(),'当前没有选中 deep')
    check(not ALARM.read_text().strip(),'已有 RTC 闹钟，保留并取消测试')
    check(run('systemctl','--user','is-active','caihong17-display.service')=='active','HW17 未运行')

def verdict(kind,events,secs,delta):
    hint = 'pwrkey' if kind=='key' else 'gpio-keys'
    if secs >= 32 or any(v[0]>0 for k,v in delta.items() if 'rtc@' in k):
        return '定时唤醒或接近超时，手动唤醒未确认'
    if secs < 3 or events != (['KEY'] if kind=='key' else ['OPEN']):
        return '提前唤醒或事件不匹配，需复核'
    if any(hint in k and v[1]>0 for k,v in delta.items()):
        return '事件和内核唤醒计数吻合'
    return '时间与事件吻合，内核未明确归因'

def test(kind):
    check(os.getuid()!=0 and os.getenv('XDG_SESSION_TYPE')=='wayland','请以普通用户在平板桌面运行')
    check(b'oneplus,caihong' in Path('/proc/device-tree/compatible').read_bytes().split(bytes(1)),'机型不符')
    check(run('busctl','get-property','org.freedesktop.login1','/org/freedesktop/login1',
              'org.freedesktop.login1.Manager','HandlePowerKey')=='s "ignore"','电源键策略异常')
    check(run('gsettings','get','org.gnome.settings-daemon.plugins.power','power-button-action')=="'nothing'",'GNOME 电源键策略异常')
    guard()
    check(mode()=='i 0','请先亮屏')
    sp.run(['sudo','-v'],check=True)
    sources()
    trigger = 'KEY' if kind=='key' else 'CLOSE'
    with socket.socket(socket.AF_UNIX) as c:
        c.settimeout(6)
        c.connect('/run/caihong17.sock')
        with c.makefile('rb',buffering=0) as f:
            def read():
                line=f.readline(32)
                check(line.endswith(b'\n'),'事件通道断开')
                return line.decode().strip()
            check(read()=='READY','HW17 事件通道未就绪')
            print('READY | 30 秒内'+('短按一次电源键，等 15 秒再短按一次' if kind=='key' else
                '合盖，等 15 秒再开盖')+'。约 40 秒后仍黑屏请先等候，勿连续按。',flush=True)
            c.settimeout(30)
            check(read()==trigger,'触发事件不符')
            c.settimeout(2)
            check(not select.select([c],[],[],3)[0],'收到额外事件，取消')
            guard()
            check(mode()=='i 3','没有正常熄屏')
            os.sync()
            before=stats()
            old=sources()
            guard()
            check(not select.select([c],[],[],0)[0],'已提前亮屏，取消')
            t=clock()
            rc=sp.run(['sudo','-n','/usr/sbin/rtcwake','-d','rtc0','-u','-m','mem','-s','35']).returncode
            secs=clock()-t
            new=sources()
            after=stats()
            time.sleep(2)
            events=[]
            while len(events)<10 and select.select([c],[],[],0)[0]:
                events.append(read())
            delta={k:tuple(a-b for a,b in zip(new[k],old[k])) for k in new.keys() & old.keys()}
            print('HW19',kind,'rc',rc,'挂起秒数',round(secs,2),'成功/失败',before,'->',after)
            print('恢复事件',events,'屏幕',mode(),'剩余闹钟',ALARM.read_text().strip() or '无')
            if kind=='key' and 'CLOSE' not in events and mode()=='i 3':
                run('busctl','--user','set-property',*PROP,'i','0')
                print('测试后补亮屏幕',mode())
            for k,v in sorted(delta.items()):
                print(k,'事件/唤醒增量',*v)
            check(rc==0 and after==(before[0]+1,before[1]),'深度挂起未通过')
            print(verdict(kind,events,secs,delta))
            sp.run(['systemctl','--user','is-active','caihong17-display.service'])

if __name__=='__main__':
    try:
        check(sys.argv[1:] in (['key'],['lid']),'用法 wake.py key 或 wake.py lid')
        test(sys.argv[1])
    except (OSError, RuntimeError, sp.SubprocessError) as e:
        sys.exit('STOP '+str(e))
