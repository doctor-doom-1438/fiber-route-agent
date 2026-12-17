"""Regenerate the report's quantitative figures from the released observations."""
from pathlib import Path
import os,json,csv
root=Path(__file__).resolve().parents[1]
os.environ["MPLCONFIGDIR"]=str(root/"_work"/"cache"/"mpl")
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.font_manager import FontProperties
import matplotlib.ticker as mt
from matplotlib.colors import LinearSegmentedColormap
plt.rcParams.update({"font.family":["Microsoft YaHei"],"axes.unicode_minus":False,
 "axes.spines.top":False,"axes.spines.right":False,"axes.spines.left":False,"axes.spines.bottom":False,
 "axes.labelcolor":"#28384a","xtick.color":"#435368","ytick.color":"#435368","text.color":"#182d42",
 "axes.edgecolor":"#c9d3de","xtick.major.size":0,"ytick.major.size":0,"font.size":10,
 "svg.fonttype":"path","pdf.fonttype":42})
blue="#174F83";orange="#BF571B";teal="#14796D";ink="#223850";gray="#657589"
out=root/"_work"/"figures";out.mkdir(exist_ok=True,parents=True)
data=root/"experiments"/"network"
j=lambda x:json.loads((data/x).read_text("utf8"))
def save(f,name):
    for ext in ("png","svg","pdf"):f.savefig(out/(name+"."+ext),dpi=320,facecolor="white",bbox_inches="tight",pad_inches=.07)
    plt.close(f)
def head(ax,s):
    ax.set_title(s,loc="left",pad=13,fontsize=11.5,fontweight="bold",color=ink)
r=j("summary.json");p=r["policies"]
rows=list(csv.DictReader((data/"per_request.csv").open(encoding="utf-8-sig")))
pairs={}
for x in rows:
    if x["status"]=="ok":pairs.setdefault(x["id"],{})[x["strategy"]]=float(x["max_latency_ms_achieved"])
delta=np.array([round(m["srlg_disjoint"]-m["edge_disjoint"],6) for m in pairs.values() if len(m)==3])
fig,ax=plt.subplots(1,2,figsize=(9.3,3.18),gridspec_kw={"wspace":.35,"width_ratios":[1.25,1]})
a=ax[0];head(a,"a   每种策略的交付与保护结果")
pos=np.array([2,1,0]);yes=np.array([m["fully_protected"] for m in p]);bad=np.array([m["delivered"] for m in p])-yes
a.barh(pos,yes,color=blue,height=.46,label="通过全部单故障检查")
a.barh(pos,bad,left=yes,color="#DF8752",height=.46,label="至少一次中断")
for y,n,m in zip(pos,yes,bad):
    a.text(n/2,y,str(n),ha="center",va="center",color="white",weight="bold",fontsize=10)
    if m:a.text(n+m/2,y,str(m),ha="center",va="center",color="#321d0e",weight="bold",fontsize=10)
    a.text(n+m+11,y,str(n+m),va="center",color=gray)
a.set(yticks=pos,yticklabels=["最快两路","链路分离","管道分离"],xlim=(0,500),ylim=(-.58,2.57),xticks=np.arange(0,501,100),xlabel="交付方案数（每种策略 700 条请求）")
a.set_axisbelow(True);a.grid(axis="x",color="#e2e8ef",lw=.7)
a.legend(loc="upper left",ncol=2,bbox_to_anchor=(-.2,-.25),fontsize=8.5,frameon=False,handlelength=1,columnspacing=1.2)
b=ax[1];head(b,"b   管道分离的时延增量")
edges=np.unique(delta);cdf=[(delta<=x).mean() for x in edges]
b.step(np.r_[-.18,edges,edges.max()+.16],np.r_[0,cdf,1],where="post",lw=2,color=teal)
b.scatter(0,cdf[0],s=32,color=teal,zorder=3)
b.text(.18,cdf[0]-.085,f"{(delta==0).sum()} 条时延不变",fontsize=9,color=teal)
b.set(xlim=(-.12,max(1,edges.max()+.08)),ylim=(-.02,1.05),xlabel="较慢一路的时延差（ms）",ylabel="累计请求比例")
b.set_axisbelow(True);b.grid(axis="y",color="#e2e8ef",lw=.7);b.yaxis.set_major_formatter(mt.PercentFormatter(xmax=1,decimals=0))
b.text(0,-.325,f"共同可行的 {len(delta)} 条请求，平均增加 {delta.mean():.3f} ms",transform=b.transAxes,fontsize=8.5,color=gray)
save(fig,"图2_策略与时延")
sens=j("inventory_sensitivity/summary.json")["scenarios"]
fig,(a,b)=plt.subplots(1,2,figsize=(9.2,3.3),gridspec_kw={"wspace":.46,"width_ratios":[1.1,1]})
head(a,"a   资源台账遗漏与保护误判")
labs=["完整记录","拆分 R1","拆分 R6","拆分 R7","拆分 R8","全部拆分"]
for i,x in enumerate(sens):
    y=5-i;l=x["false_protection_per_delivered"]*100
    a.hlines(y,0,l,lw=2.5,color="#e6ae8e");a.scatter(l,y,c=orange if i else teal,s=32,zorder=3)
    a.text(l+1.1,y,f'{l:.1f}%  ({x["falsely_protected"]}/{x["delivered"]})',va="center",fontsize=8.8)
a.set(yticks=np.arange(5,-1,-1),yticklabels=labs,xlim=(-.6,43),ylim=(-.55,5.5),xticks=[0,10,20,30],xlabel="误判数 / 该台账下交付数（%）")
a.set_axisbelow(True);a.grid(axis="x",color="#e5eaf0",lw=.65)
head(b,"b   不同业务约束下的保护能力")
bw=r["workload"]["bandwidths_mbps"];ms=r["workload"]["latency_limits_ms"]
z=np.zeros((5,5),dtype=int)
for x in rows:
    if x["strategy"]=="srlg_disjoint" and x["status"]=="ok":z[bw.index(int(x["bandwidth_mbps"])),ms.index(int(x["max_latency_ms"]))]+=1
b.imshow(z,aspect="auto",vmin=0,vmax=28,cmap=LinearSegmentedColormap.from_list("cap",["#f1f5f8","#9fc7d5","#174f83"]))
for i in range(5):
    for k in range(5):b.text(k,i,str(z[i,k]),color="white" if z[i,k]>=21 else ink,ha="center",va="center",fontsize=10,weight="bold")
b.set(xticks=range(5),xticklabels=ms,yticks=range(5),yticklabels=bw,xlabel="每路时延上限（ms）",ylabel="带宽（Mbps）")
save(fig,"图3_台账与边界")
fig,axes=plt.subplots(1,2,figsize=(9.4,2.9),gridspec_kw={"wspace":.24})
cases=j("typical_case.json")
for k,(ax,strategy) in enumerate(zip(axes,["edge_disjoint","srlg_disjoint"])):
    routes=cases[strategy]["paths"]
    head(ax,["a   链路分离方案","b   管道分离方案"][k])
    for i,route in enumerate(routes):
        y=1-i
        x=np.arange(len(route["nodes"]))
        ax.plot(x,[y]*len(x),color=[blue,teal][i],lw=1.7,zorder=1)
        for u,name in enumerate(route["nodes"]):
            ax.scatter([u],[y],s=360,facecolor="white",edgecolor=[blue,teal][i],lw=1.5,zorder=2)
            ax.text(u,y,name,ha="center",va="center",fontsize=9,weight="bold")
        topo=json.loads((root/"src"/"topology.json").read_text("utf8"))
        ed={e["id"]:e for e in topo["edges"]}
        for h,eid in enumerate(route["edge_ids"]):
            e=ed[eid];risk=e["srlgs"][0];col=orange if k==0 and risk=="R1" else gray
            ax.text(h+.5,y+.16,risk,ha="center",va="center",color=col,weight="bold")
            ax.text(h+.5,y-.19,f'{e["latency_ms"]:g} ms',ha="center",color=gray,fontsize=8.3)
        ax.text(3.36,y,f'{route["latency_ms"]:.1f} ms',fontsize=10,va="center",ha="left",color=[blue,teal][i],weight="bold")
    ax.text(-.04,-.63,["R1 同时影响两路，业务中断","R1 仅影响主路，备路仍然可用"][k],fontsize=9.8,color=[orange,teal][k])
    ax.set(xlim=(-.22,4.04),ylim=(-.79,1.45));ax.axis("off")
save(fig,"图1_双路由")
(out/"derived.json").write_text(json.dumps(dict(n=len(delta),zero=int((delta==0).sum()),mean=float(delta.mean()),maximum=float(delta.max()),p95=float(np.quantile(delta,.95)),grid=z.tolist()),indent=2),"utf8")

