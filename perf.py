"""Caihong HW2.0 baseline. Run in a local desktop terminal as a regular user."""
import os, platform, re, shutil, subprocess, time
from pathlib import Path as P
from statistics import mean

def read(path):
    try: return P(path).read_text().strip()
    except OSError: return ''

def probe(cmd,pattern):
    if not shutil.which(cmd[0]):
        print(cmd[0],'未安装'); return
    try:
        r=subprocess.run(cmd,env=dict(os.environ,LC_ALL='C'),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,errors='replace',timeout=10)
        hits=[s.strip() for s in r.stdout.splitlines() if re.search(pattern,s)]
        print(cmd[0], 'rc',r.returncode,*hits[:12],sep=' | ')
    except (OSError,subprocess.TimeoutExpired): print(cmd[0],'不可用或超时')

def cpu():
    a=list(map(int,read('/proc/stat').splitlines()[0].split()[1:9]))
    return sum(a),sum(a[3:5])

def sample(gpu,policies,n=15):
    start=cpu()
    freq={p:[] for p in policies+gpu}
    for _ in range(n):
        time.sleep(1)
        for p,vals in freq.items():
            v=read(p/('cur_freq' if p in gpu else 'scaling_cur_freq'))
            if v.isdigit(): vals.append(int(v)/(1e6 if p in gpu else 1e3))
    end=cpu()
    print('CPU 全机平均忙碌 %.1f%%'%(100*(1-(end[1]-start[1])/max(1,end[0]-start[0]))))
    for p,v in freq.items():
        if v: print(p.name,'采样 MHz 均值/峰值',round(mean(v)),round(max(v)))
    temps=[]
    for t in P('/sys/class/thermal').glob('thermal_zone*'):
        name=read(t/'type')
        v=read(t/'temp')
        if re.search('cpu|gpu|soc|cluster|silver|gold|prime',name,re.I) and v.isdigit():
            temps.append((int(v)/1000,name))
    print('末次温度 °C',sorted(temps,reverse=True)[:4] or '不可读')
    print('内存 kB', ' '.join(line for line in read('/proc/meminfo').splitlines() if line.startswith(('MemAvailable:','SwapFree:'))))
    print('内存压力',read('/proc/pressure/memory').splitlines()[:1])

def main():
    if platform.machine()!='aarch64' or 'oneplus,caihong' not in read('/proc/device-tree/compatible').split(chr(0)):
        raise SystemExit('STOP 未确认本机为 caihong ARM64，请在平板终端执行')
    if os.geteuid()==0: raise SystemExit('请勿使用 sudo')
    print('HW20',platform.release(),os.getenv('XDG_SESSION_TYPE'), 'codex',bool(shutil.which('codex')))
    policies=sorted(P('/sys/devices/system/cpu/cpufreq').glob('policy*'))
    for p in policies:
        print(p.name,*[read(p/k) or '?' for k in ('related_cpus','scaling_governor','scaling_max_freq','cpuinfo_max_freq')])
    gpu=[p for p in P('/sys/class/devfreq').glob('*') if re.search('gpu|kgsl|adreno',p.name,re.I)]
    print('GPU devfreq', [p.name for p in gpu])
    probe(['glxinfo','-B'],r'Accelerated:|OpenGL renderer|OpenGL version string')
    probe(['vulkaninfo','--summary'],r'deviceName|driverName|driverInfo|apiVersion')
    probe(['vainfo'],r'Driver version|VLD')
    print('视频节点',[(v.name,read(v/'name')) for v in P('/sys/class/video4linux').glob('video*') if re.search('iris|decoder|encoder',read(v/'name'),re.I)])
    print('请保持空闲 15 秒',flush=True)
    sample(gpu,policies)
    if input('可选视频对照：准备好暂停的视频，按回车后 10 秒内切回播放，输入 q 跳过 > ').strip().lower()=='q': return
    time.sleep(10)
    print('播放中采样 20 秒',flush=True)
    sample(gpu,policies,20)
    print('完成。视频节点和驱动信息不能证明浏览器正在硬解。')
if __name__=='__main__': main()
