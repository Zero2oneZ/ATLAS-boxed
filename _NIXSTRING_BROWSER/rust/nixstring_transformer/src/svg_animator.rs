//! SVG animator for the Nixi transformer.
//!
//! Generates the tornado SVG environment: pure SVG + JS math.
//! No shapes, no text, no particles — only Fibonacci spirals
//! calculated from mouse position through center reflection.

pub struct SvgAnimator;

impl SvgAnimator {
    pub fn new() -> Self {
        Self
    }

    /// Build the complete tornado SVG document.
    pub fn build_frame(&self, _phase: bool, _cycle: u64) -> String {
        // Phase toggles background hue slightly
        let bg = if _phase { "#050508" } else { "#08050a" };

        format!(r##"<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="100%" height="100%" viewBox="0 0 1920 1080" preserveAspectRatio="xMidYMid slice">
  <rect width="100%" height="100%" fill="{}"/>

  <script type="text/javascript"><![CDATA[
    const PHI = 1.618033988749895;
    const TWO_PI = Math.PI * 2;
    const MAX_SPIRALS = 64;

    const S = {{
      mouseX: 960, mouseY: 540,
      prevMX: 960, prevMY: 540,
      mouseVel: 0,
      spirals: [], nextId: 0, spawnCooldown: 0,
      lights: [{{x:0,y:0}},{{x:1920,y:0}},{{x:0,y:1080}},{{x:1920,y:1080}}]
    }};

    function calcLight(x, y) {{
      const colors = [[0xff,0x00,0x44],[0x00,0xff,0xcc],[0xa8,0x55,0xf7],[0xf5,0x9e,0x0b]];
      let r=0,g=0,b=0,tw=0;
      for(let i=0;i<4;i++){{
        const d=Math.hypot(x-S.lights[i].x,y-S.lights[i].y);
        const w=1/(1+d/400); tw+=w;
        r+=colors[i][0]*w; g+=colors[i][1]*w; b+=colors[i][2]*w;
      }}
      return tw>0?`rgb(${{Math.floor(r/tw)}},${{Math.floor(g/tw)}},${{Math.floor(b/tw)}})`:'#fff';
    }}

    function fibR(n){{return Math.pow(PHI,n/2)*2;}}
    function fibA(n){{return n*TWO_PI/(PHI*PHI);}}

    function bez(t,p0,p1,p2,p3){{
      const u=1-t,tt=t*t,uu=u*u,uuu=uu*u,ttt=tt*t;
      return{{x:uuu*p0.x+3*uu*t*p1.x+3*u*tt*p2.x+ttt*p3.x,y:uuu*p0.y+3*uu*t*p1.y+3*u*tt*p2.y+ttt*p3.y}};
    }}

    function spawnSpiral(t, life, wp){{
      const cx=960,cy=540,mx=S.mouseX,my=S.mouseY;
      const rx=3*cx-2*mx,ry=3*cy-2*my;
      const midX=(mx+rx)/2,midY=(my+ry)/2;
      const dx=rx-mx,dy=ry-my,len=Math.hypot(dx,dy)||1;
      const px=-dy/len,py=dx/len;
      const off=(Math.min(1920,1080)/4)*(1+Math.sin(wp)*0.3);
      return{{
        id:S.nextId++,birth:t,life,
        p0:{{x:mx,y:my}},p1:{{x:midX+px*off,y:midY+py*off}},
        p2:{{x:midX-px*off*0.5,y:midY-py*off*0.5}},p3:{{x:rx,y:ry}},
        fi:0,sa:Math.random()*TWO_PI,szs:0,ms:40+Math.random()*40,wp,act:true
      }};
    }}

    const svg = document.documentElement;
    const spG = document.createElementNS('http://www.w3.org/2000/svg','g');
    svg.appendChild(spG);
    const vl = document.createElementNS('http://www.w3.org/2000/svg','line');
    vl.setAttribute('stroke-dasharray','2 8'); vl.setAttribute('opacity','0.12');
    spG.appendChild(vl);
    const mr = document.createElementNS('http://www.w3.org/2000/svg','rect');
    mr.setAttribute('fill','none'); mr.setAttribute('stroke','#00ffcc'); mr.setAttribute('opacity','0.15');
    spG.appendChild(mr);
    const sps=[];

    let last=performance.now();
    function tick(now){{
      const dt=(now-last)/1000; last=now;

      S.prevMX=S.mouseX; S.prevMY=S.mouseY;
      const mdx=S.mouseX-S.prevMX,mdy=S.mouseY-S.prevMY;
      S.mouseVel+=(Math.hypot(mdx,mdy)/Math.max(dt,0.001)-S.mouseVel)*0.1;

      S.spawnCooldown-=dt;
      if(S.mouseVel>50&&S.spawnCooldown<=0&&S.spirals.length<MAX_SPIRALS){{
        S.spirals.push(spawnSpiral(now/1000,1.5+Math.random()*1.5,Math.random()*TWO_PI));
        S.spawnCooldown=0.08;
      }}

      const cx=960,cy=540,rx=3*cx-2*S.mouseX,ry=3*cy-2*S.mouseY;
      vl.setAttribute('x1',S.mouseX); vl.setAttribute('y1',S.mouseY);
      vl.setAttribute('x2',rx); vl.setAttribute('y2',ry);
      vl.setAttribute('stroke',calcLight((S.mouseX+rx)/2,(S.mouseY+ry)/2));

      const mx=2*cx-S.mouseX,my=2*cy-S.mouseY;
      mr.setAttribute('x',mx-6); mr.setAttribute('y',my-6);
      mr.setAttribute('width',12); mr.setAttribute('height',12);

      let ai=0;
      for(let i=0;i<S.spirals.length;i++){{
        const sp=S.spirals[i],elapsed=(now/1000)-sp.birth,lt=elapsed/sp.life;
        if(lt>=1){{sp.act=false;continue;}}
        let sizeT,bezT,speedT;
        if(lt<=0.5){{sizeT=1-lt*2;bezT=lt*2;speedT=lt*2;}}
        else{{sizeT=(lt-0.5)*2;bezT=1-(lt-0.5)*2;speedT=1-(lt-0.5)*2;}}

        const pos=bez(bezT,sp.p0,sp.p1,sp.p2,sp.p3);
        const zs=1+speedT*8;
        sp.fi+=(0.3+speedT*4)*dt;
        const fr=fibR(sp.fi),fa=fibA(sp.fi)+sp.sa;
        sp.szs+=0.8*zs*dt;
        const z=(Math.sin(sp.szs)+1)*0.5;
        const sx=pos.x+Math.cos(fa)*fr*sizeT,sy=pos.y+Math.sin(fa)*fr*sizeT;
        const cs=sp.ms*sizeT;

        let op=1;
        if(lt<0.1)op=lt/0.1;
        else if(lt>0.8)op=(1-lt)/0.2;

        let el=sps[ai];
        if(!el){{el=document.createElementNS('http://www.w3.org/2000/svg','rect');el.setAttribute('fill','none');spG.appendChild(el);sps[ai]=el;}}
        el.setAttribute('x',sx-cs/2); el.setAttribute('y',sy-cs/2);
        el.setAttribute('width',Math.max(0,cs)); el.setAttribute('height',Math.max(0,cs));
        el.setAttribute('stroke',calcLight(sx,sy));
        el.setAttribute('stroke-width',0.5+z*2+sizeT*2);
        el.setAttribute('opacity',op*0.7);
        el.setAttribute('transform','rotate('+((sp.szs*60)).toFixed(1)+','+sx.toFixed(1)+','+sy.toFixed(1)+') scale('+(0.5+sizeT*0.5).toFixed(2)+')');
        el.style.display='block'; ai++;
      }}
      for(let i=ai;i<sps.length;i++)if(sps[i])sps[i].style.display='none';
      S.spirals=S.spirals.filter(s=>s.act);
      requestAnimationFrame(tick);
    }}

    document.addEventListener('mousemove',e=>{{S.mouseX=e.clientX;S.mouseY=e.clientY;}});
    requestAnimationFrame(tick);
  ]]></script>
</svg>"##, bg)
    }
}
