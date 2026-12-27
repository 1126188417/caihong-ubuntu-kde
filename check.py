"""Caihong Ubuntu HW1.2: read-only preflight, no writes to partitions or settings."""
from pathlib import Path
import os,sys,subprocess,struct,zlib,time,stat
def check(ok,why):
    if not ok: raise ValueError(why)
def run(*args):
    try:
        p=subprocess.run(args,capture_output=True,text=True,timeout=10,env=dict(os.environ,LC_ALL='C',PATH='/usr/sbin:/usr/bin:/sbin:/bin'))
        return (p.stdout or p.stderr).strip()
    except (OSError,subprocess.TimeoutExpired):
        return 'unavailable'
def clock():
    print('=== CLOCK ===',time.strftime('%F %T %Z'))
    print(run('timedatectl','show','-p','Timezone','-p','NTPSynchronized','-p','NTP'))
    print('chrony',run('systemctl','is-enabled','chrony'),run('systemctl','is-active','chrony'))
    for l in run('chronyc','-n','tracking').splitlines():
        if l.startswith(('Stratum','Ref time','System time','Leap status','506')): print(l)
    for l in run('chronyc','-n','sources').splitlines():
        f=l.split()
        if f and f[0].startswith(('^','#','=')):print(f[0],*f[2:6])
    print('NTS bootstrap',Path('/etc/chrony/nts-bootstrap-ubuntu.crt').is_file())
    for d in Path('/sys/class/rtc').glob('rtc*'):
        print(d.name,*[f.name+'='+f.read_text().strip() for f in (d/n for n in ('name','date','time','hctosys')) if f.is_file()])
    print('saved clock',run('dpkg-query','-W','fake-hwclock'))
    lines=run('journalctl','-b','-u','chrony','--no-pager','-o','cat','-n','80').lower()
    print('log counts', {w:lines.count(w) for w in ['selected source','clock was stepped','certificate','unreachable','failed','offline']})
def read_table(f,bs,n,i):
    f.seek(i*bs)
    h=bytearray(f.read(bs))
    check(len(h)==bs and h[:8]==b'EFI PART','GPT header')
    sz,crc=struct.unpack_from('<II',h,12)
    h[16:20]=bytes(4)
    check(92<=sz<=bs and zlib.crc32(h[:sz])==crc,'header CRC')
    cur,alt,first,last=struct.unpack_from('<QQQQ',h,24)
    pos,count,width,crc=struct.unpack_from('<QIII',h,72)
    check(cur==i and alt==n-i and 1<first<=last<n-1,'GPT bounds')
    check(1<=count<=4096 and width==128,'GPT table size')
    length=count*width
    check((2<=pos and pos*bs+length<=first*bs) if i==1 else (last<pos and pos*bs+length<=(n-1)*bs),'GPT location')
    f.seek(pos*bs)
    entries=f.read(length)
    check(len(entries)==length and zlib.crc32(entries)==crc,'entries CRC')
    return h[40:72],entries
def slots(f,bs,n):
    a=read_table(f,bs,n,1)
    check(a==read_table(f,bs,n,n-1),'GPT copies differ')
    entries=a[1]
    result={}
    for j in range(0,len(entries),128):
        e=entries[j:j+128]
        if not any(e[:16]):continue
        name=e[56:].decode('utf-16le',errors='replace').split(chr(0))[0]
        if name not in ('boot_a','boot_b'):continue
        check(name not in result,'duplicate label')
        start,end=struct.unpack_from('<QQ',e,32)
        result[name]=(1+j//128,start*bs,(end-start+1)*bs,e[54])
    check(set(result)=={'boot_a','boot_b'},'boot labels')
    return result
def board():
    check(b'oneplus,caihong' in Path('/proc/device-tree/compatible').read_bytes().split(bytes(1)),'not caihong')
    print('=== BOOT ===',os.uname().release)
    check(os.stat('/').st_dev==os.stat('/dev/sda14').st_rdev,'different root')
    d=Path('/sys/class/block/sde')
    bs=int((d/'queue/logical_block_size').read_text())
    check(bs==4096,'unexpected logical block')
    n=int((d/'size').read_text())*512//bs
    with open('/dev/sde','rb',buffering=0) as disk:
        info=slots(disk,bs,n)
    print('GPT primary + backup CRC and entries OK')
    for name,num,offset in [('boot_a',13,498622464),('boot_b',48,2187227136)]:
        idx,start,size,b=info[name]
        dev=Path('/dev/disk/by-partlabel')/name
        check((idx,start,size)==(num,offset,201326592) and dev.resolve()==Path('/dev/sde'+str(num)),name+' layout')
        with dev.open('rb') as f:
            h=f.read(4096)
            check(h[:8]==b'ANDROID!',name+' header')
            version=int.from_bytes(h[40:44],'little')
            match=os.uname().release.encode() in f.read(64*1024*1024)
        print(name,'flags',hex(b),'active',bool(b&4),'successful',bool(b&64),'unbootable',bool(b&128),'header',version,'kernel_string',match)
def dirs():
    print('=== OWNER ===')
    for p in ['/etc','/etc/systemd','/etc/systemd/system','/etc/chrony','/usr/local','/usr/local/sbin','/usr/local/sbin/caihong-firstboot-setup.sh','/usr/local/sbin/caihong-auto-brightness-opt','/etc/systemd/system/caihong-firstboot.service']:
        if os.path.lexists(p):
            s=os.lstat(p)
            print(p,s.st_uid,s.st_gid,stat.filemode(s.st_mode))
if __name__=='__main__':
    for fn in (clock,dirs,board):
        try:fn()
        except (ValueError,OSError) as exc:print('STOP',fn.__name__,str(exc));sys.exit(1)
