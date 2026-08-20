#!/usr/bin/env python3
"""intake — the questionnaire EVERY Claude faces FIRST. Forces a clear task (idiot-proof by design),
names the session, and ROUTES to an existing matching Claude or BIRTHS a new one. Self-organizing
session registry in ATLAS/sessions/. Run by claude-here before the real `claude` launches."""
import json, os, re, random, datetime
ATLAS="/data/Projects/ATLAS"; SESS=os.path.join(ATLAS,"sessions"); os.makedirs(SESS,exist_ok=True)
ADJ=["calm","sharp","bright","deep","swift","keen","bold","quiet","lucid","prime","amber","slate"]
NOUN=["otter","falcon","cedar","quartz","delta","ember","harbor","vector","atlas","probe","loom","kiln"]
AREAS={"gently":"/data/Projects/gently","atlas":ATLAS,"makeup":"/data/Projects/rigging/tools_streaming",
 "clothes":"/data/Projects/MySpace++/studio","studio":"/data/Projects/MySpace++/studio",
 "medialab":"/data/Projects/MediaLab","trade":"/data/Projects/trade-blob","engine":ATLAS}

PAL=[(200,150,255),(255,107,157),(0,212,170),(68,136,255),(255,170,51),(124,227,139),(255,98,98),(91,200,255)]
def agent_color(name):
    c=PAL[sum(map(ord,name))%len(PAL)]; return f"{c[0]};{c[1]};{c[2]}"

def nerve_coord(cwd):
    """the agent sits AT its scope's nerve coordinate — find the deepest node whose path contains cwd."""
    cwd=os.path.realpath(cwd); best=("[{[-1,A]{}}]",-1)   # default: the host root A
    try:
        for ln in open(os.path.join(ATLAS,"directory_nerve.jsonl")):
            r=json.loads(ln); p=r.get("path","")
            if not p or "*" in p: continue
            rp=os.path.realpath(p)
            if (cwd==rp or cwd.startswith(rp+"/")) and len(rp)>best[1]: best=(r["coordinate"],len(rp))
    except Exception: pass
    return best[0]

def ask(q, required=True):
    while True:
        try: v=input(f"  {q}\n  > ").strip()
        except EOFError: return ""
        if v or not required: return v
        print("  (required — explain it properly. idiot-proof by design.)")

def load():
    out=[]
    for f in os.listdir(SESS):
        if f.endswith(".json"):
            try: out.append(json.load(open(os.path.join(SESS,f))))
            except Exception: pass
    return out

def score(task, s):
    tw=set(re.findall(r"\w{3,}",task.lower()))
    sw=set(re.findall(r"\w{3,}",(s.get("task","")+" "+s.get("scope","")).lower()))
    return len(tw & sw)

def main():
    print("\n══ ATLAS intake · name your task before a Claude is spun (idiot-proof by design) ══\n")
    task =ask("What are you working on? (one line)")
    scope=ask(f"Scope/area? ({' '.join(AREAS)} — or type your own)")
    done =ask("What does DONE look like?")
    ranked=sorted(load(), key=lambda s:score(task,s), reverse=True)
    chosen=None
    if ranked and score(task,ranked[0])>=2:
        m=ranked[0]
        a=ask(f"\n  ↳ existing Claude '{m['name']}' on '{m['scope']}' matches: \"{m['task'][:50]}\".\n"
              f"    [r]oute there, or [n]ew Claude?", required=False).lower()
        if a.startswith("r"): chosen=m
    if not chosen:
        name=f"{random.choice(ADJ)}-{random.choice(NOUN)}"
        cwd=AREAS.get(scope.lower().strip(), ATLAS)
        chosen={"name":name,"scope":scope,"task":task,"done":done,"cwd":cwd,
                "coordinate":nerve_coord(cwd),
                "value":task[:90],"created":datetime.datetime.now().isoformat(timespec="seconds")}
        json.dump(chosen, open(os.path.join(SESS,name+".json"),"w"), indent=1)
        print(f"\n  🐣 birthed Claude '{name}'  · scope={scope} · → {cwd}\n     coordinate {chosen['coordinate']}")
    else:
        if not chosen.get("coordinate"):                      # backfill + persist for older sessions
            chosen["coordinate"]=nerve_coord(chosen["cwd"])
            json.dump(chosen, open(os.path.join(SESS,chosen['name']+".json"),"w"), indent=1)
        print(f"\n  ↪ routing to existing Claude '{chosen['name']}' · → {chosen['cwd']}\n     coordinate {chosen['coordinate']}")
    # register in the ATLAS presence board + write the launch env claude-here will source
    os.system(f"ATLAS_AGENT_ID=cc-{chosen['name']} ATLAS_WHO='{chosen['name']}' "
              f"{ATLAS}/bin/atlas here '{task[:48]}' >/dev/null 2>&1")
    cm=os.path.join(chosen["cwd"],"CLAUDE.md")
    clr=agent_color(chosen['name'])
    with open("/tmp/claude-launch.env","w") as f:
        f.write(f"export START_DIR={chosen['cwd']!r}\nexport CLAUDE_SESSION_NAME={chosen['name']!r}\n"
                f"export CLAUDE_SCOPE={chosen['scope']!r}\nexport CLAUDE_COLOR={clr!r}\n"
                f"export CLAUDE_COORD={chosen.get('coordinate','[{[-1,A]{}}]')!r}\n")
    print(f"  CLAUDE.md: {'✓ '+cm if os.path.isfile(cm) else '(L0 /data/Projects/CLAUDE.md chain applies)'}  [protected — not clobbered]")
    print("  who else is here:")
    os.system(f"{ATLAS}/bin/atlas who 2>/dev/null | head -8")
    print()

if __name__=="__main__": main()
