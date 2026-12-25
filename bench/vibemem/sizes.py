"""Compressed image size (registry manifest) and causal history of every target, nothing pulled:
python sizes.py test.parquet files.json sizes.json (files.json: [path, bytes] of the dataset's files, HfApi.list_repo_tree)."""
import json,sys,re,collections,urllib.request,concurrent.futures as cf,pandas as pd
df=pd.read_parquet(sys.argv[1]); files=json.load(open(sys.argv[2]))
num=lambda s:int(s.rsplit('-',1)[1])
hist=collections.defaultdict(list)
for p,s in files:
    m=re.match(r'history/([^/]+)/([^/]+)/([^/]+)/[^/]+\.traj\.json$',p)
    if m: hist[m.group(2)].append((num(m.group(3)),s))
ACC='application/vnd.oci.image.index.v1+json,application/vnd.docker.distribution.manifest.list.v2+json,application/vnd.docker.distribution.manifest.v2+json,application/vnd.oci.image.manifest.v1+json'
def get(u,h):
    return json.load(urllib.request.urlopen(urllib.request.Request(u,headers=h),timeout=40))
def size(img):
    r,t=img.replace('docker.io/','').rsplit(':',1)
    for k in range(3):
        try:
            tok=get(f'https://auth.docker.io/token?service=registry.docker.io&scope=repository:{r}:pull',{})['token']
            h={'Authorization':'Bearer '+tok,'Accept':ACC}
            m=get(f'https://registry-1.docker.io/v2/{r}/manifests/{t}',h)
            if 'manifests' in m:
                d=[x for x in m['manifests'] if x['platform']['architecture']=='amd64'][0]['digest']
                m=get(f'https://registry-1.docker.io/v2/{r}/manifests/{d}',h)
            return sum(l['size'] for l in m['layers']),[ (l['digest'],l['size']) for l in m['layers']]
        except Exception as e: err=str(e)
    return None,err
with cf.ThreadPoolExecutor(8) as ex: sz=list(ex.map(size,df.image_name))
rows=[]
for (i,r),(s,l) in zip(df.iterrows(),sz):
    T=num(r.instance_id); H=[(n,b) for n,b in hist[r.repo.replace('/','__')] if n<T]
    rows.append(dict(id=r.instance_id,lang=r.language,img_mb=None if s is None else round(s/1e6),n_hist=len(H),hist_mb=round(sum(b for _,b in H)/1e6,2),layers=l if s else str(l)))
json.dump(rows,open(sys.argv[3],'w'))
d=pd.DataFrame(rows).drop(columns='layers'); print(d.describe().to_string()); print('no history:',d[d.n_hist==0].id.tolist()); print(d[(d.img_mb<=800)].sort_values('img_mb').to_string())
