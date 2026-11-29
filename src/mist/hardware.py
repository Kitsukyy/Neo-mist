"""Non-invasive basic hardware snapshot; no installation or elevated commands."""
from datetime import datetime,timezone
from pathlib import Path
import os,platform,shutil,subprocess

def _read(path):
    try:return Path(path).read_text().strip()
    except OSError:return None

def _integer(path):
    try:return int(_read(path))
    except (TypeError,ValueError):return None

def snapshot(storage='.'):
    mem={}
    for line in (_read('/proc/meminfo') or '').splitlines():
        key,_,value=line.partition(':')
        try:mem[key]=int(value.split()[0])*1024
        except (ValueError,IndexError):pass
    available=mem.get('MemAvailable');cgroup_limit=_integer('/sys/fs/cgroup/memory.max');used=_integer('/sys/fs/cgroup/memory.current')
    if cgroup_limit is not None and used is not None:available=max(0,min(available,cgroup_limit-used)) if available is not None else max(0,cgroup_limit-used)
    gpus=[]
    for p in sorted(Path('/sys/class/drm').glob('card[0-9]*/device')):
        vendor=_read(p/'vendor')
        if vendor not in ('0x1002','0x10de','0x8086'):continue
        total=_integer(p/'mem_info_vram_total');busy=_integer(p/'mem_info_vram_used')
        gpus.append({'vendor':{'0x1002':'AMD','0x10de':'NVIDIA','0x8086':'Intel'}[vendor],
            'device':p.parent.name,'vram_total_bytes':total,'vram_available_bytes':max(0,total-busy) if total is not None and busy is not None else None,'source':'sysfs'})
    if shutil.which('nvidia-smi'):
        try:
            result=subprocess.run(['nvidia-smi','--query-gpu=name,memory.total,memory.free','--format=csv,noheader,nounits'],capture_output=True,text=True,timeout=2,check=True)
            for line in result.stdout.splitlines():
                name,total,free=[x.strip() for x in line.split(',')]
                gpus.append({'vendor':'NVIDIA','device':name,'vram_total_bytes':int(total)*1048576,'vram_available_bytes':int(free)*1048576,'source':'nvidia-smi'})
        except (OSError,ValueError,subprocess.SubprocessError):pass
    temperatures=[]
    for p in sorted(Path('/sys/class/thermal').glob('thermal_zone*/temp')):
        t=_integer(p)
        if t is not None and -20000<t<150000:temperatures.append({'sensor':p.parent.name,'celsius':t/1000})
    try:disk=shutil.disk_usage(storage)._asdict()
    except OSError:disk=None
    try:cpus=len(os.sched_getaffinity(0))
    except AttributeError:cpus=os.cpu_count()
    return {'schema_version':1,'observed_at':datetime.now(timezone.utc).isoformat(),'system':platform.system(),
        'machine':platform.machine(),'cpu':platform.processor() or next((v.partition(':')[2].strip() for v in (_read('/proc/cpuinfo') or '').splitlines() if v.startswith('model name')), 'unknown'),'logical_cpus':os.cpu_count(),'available_cpus':cpus,
        'ram_total_bytes':mem.get('MemTotal'),'ram_available_bytes':available,'cgroup_memory_limit_bytes':cgroup_limit,
        'gpus':gpus,'disk':disk,'temperatures':temperatures,'load_average':list(os.getloadavg()) if hasattr(os,'getloadavg') else None,
        'limitations':['GPU availability does not establish runtime acceleration support.','Unavailable telemetry is null, never zero.','Snapshot resources may change before inference.']}

def compatibility(hardware, *, file_bytes, context_tokens=4096, kv_bytes_per_token=None):
    if type(file_bytes) is not int or file_bytes<=0 or type(context_tokens) is not int or context_tokens<=0:raise ValueError('Positive sizes required')
    if kv_bytes_per_token is not None and (type(kv_bytes_per_token) is not int or kv_bytes_per_token<=0):raise ValueError('Invalid KV estimate')
    # Runtime buffers vary by architecture/backend. This is a planning heuristic.
    estimate=int(file_bytes*1.5)+512*1048576+(kv_bytes_per_token*context_tokens if kv_bytes_per_token is not None else 0)
    available=hardware.get('ram_available_bytes')
    return {'mode':'basic','estimated_ram_bytes':estimate,'measurement':False,'context_tokens':context_tokens,
        'kv_estimate_included':kv_bytes_per_token is not None,'status':'unknown' if available is None else 'insufficient' if available<estimate else 'candidate_requires_empirical_validation',
        'execution':'cpu_candidate','gpu_support':'unverified','limitations':['1.5x weights plus 512 MiB heuristic; architecture-specific KV may be missing.','No model is loaded or downloaded.']}


def model_recommendations(models,hardware):
    """Basic startup advice from configured requirements, never routing evidence."""
    rows=[]
    for m in models:
        if m.external:
            rows.append({'model_id':m.id,'status':'external_requires_explicit_quota','measurement':False});continue
        size=m.local_weights_bytes
        if m.provider=='fake':
            rows.append({'model_id':m.id,'status':'simulation_only','measurement':False});continue
        rows.append({'model_id':m.id,**(compatibility(hardware,file_bytes=size,context_tokens=m.context_tokens)
            if size is not None else {'status':'local_weight_requirements_unknown','measurement':False})})
    return rows
