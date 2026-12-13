var Y=class o{instance=null;inputs=new Map;static isRuntimeAvailable(){let t=globalThis;return!!(t.rive&&typeof t.rive.Rive=="function")}mount(t,i,s="CompanionSM",e,r){if(!o.isRuntimeAvailable())return r?.(),!1;this.destroy();let n=globalThis;try{return this.instance=new n.rive.Rive({src:i,canvas:t,autoplay:!0,stateMachines:s,onLoad:()=>{this.instance?.resizeDrawingSurfaceToCanvas?.();let l=this.instance?.stateMachineInputs(s)??[];this.inputs=new Map(l.map(f=>[f.name,f])),e?.()},onLoadError:()=>r?.()}),!0}catch{return r?.(),!1}}applyState(t){let i=(s,e)=>{let r=this.inputs.get(s);r&&(r.value=e)};i("isWorking",t==="working"),i("isFocusDnd",t==="focus_dnd"),i("isTravelShield",t==="travel_shield"),t==="celebrate"&&this.inputs.get("celebrate")?.fire?.()}destroy(){this.instance?.cleanup(),this.instance=null,this.inputs.clear()}};var st=`
attribute vec2 a_uv;
varying vec2 v_uv;

uniform float u_breath;
uniform float u_headRot;
uniform vec2 u_headShift;
uniform float u_earRotL;
uniform float u_earRotR;
uniform vec2 u_gaze;
uniform vec2 u_neckPivot;
uniform vec2 u_eyesCenter;
uniform vec2 u_earPivotL;
uniform vec2 u_earTipL;
uniform vec2 u_earPivotR;
uniform vec2 u_earTipR;
uniform float u_hasTail;
uniform vec2 u_tailPivot;
uniform vec2 u_tailTip;
uniform float u_tailRot;
uniform float u_tailGuardX;
uniform float u_tailGuardSide;
uniform vec4 u_tailFoldEdge;
uniform vec2 u_tailFoldEnd;
uniform vec2 u_tailSwayScale;
uniform float u_isFullBody;
uniform vec2 u_camCenter;
uniform float u_camZoom;

float rigSmoothstep(float e0, float e1, float x) {
  float t = clamp((x - e0) / (e1 - e0), 0.0, 1.0);
  return t * t * (3.0 - 2.0 * t);
}

vec2 rotDelta(vec2 p, vec2 c, float ang) {
  float ca = cos(ang);
  float sa = sin(ang);
  vec2 r = p - c;
  return vec2(r.x * ca - r.y * sa - r.x, r.x * sa + r.y * ca - r.y);
}

float earWeight(vec2 p, vec2 pivot, vec2 tip) {
  vec2 d = tip - pivot;
  float len = max(length(d), 0.0001);
  vec2 dir = d / len;
  vec2 perpDir = vec2(-dir.y, dir.x);
  vec2 rel = p - pivot;
  float proj = dot(rel, dir);
  float perp = dot(rel, perpDir);
  return rigSmoothstep(-0.015, 0.055, proj) * rigSmoothstep(0.145, 0.055, abs(perp));
}

float tailWeight(vec2 p, vec2 pivot, vec2 tip, bool hasEdge, float dist) {
  vec2 axis = tip - pivot;
  float len = max(length(axis), 0.0001);
  vec2 dir = axis / len;
  vec2 rel = p - pivot;
  float proj = dot(rel, dir);
  float perp = abs(dot(rel, vec2(-dir.y, dir.x)));
  float sideWeight = rigSmoothstep(0.105, 0.045, perp);
  if (hasEdge) {
    sideWeight = rigSmoothstep(0.0, 0.04, dist);
    proj = length(rel);
  }
  return rigSmoothstep(0.015, 0.12, proj) * sideWeight * (1.0 - rigSmoothstep(len + 0.08, len + 0.16, proj));
}

void main() {
  vec2 p = a_uv;
  v_uv = a_uv;

  float wL = earWeight(p, u_earPivotL, u_earTipL);
  float wR = earWeight(p, u_earPivotR, u_earTipR);
  vec2 p1 = p + wL * rotDelta(p, u_earPivotL, u_earRotL) + wR * rotDelta(p, u_earPivotR, u_earRotR);

  float wHead = rigSmoothstep(u_neckPivot.y + 0.09, u_neckPivot.y - 0.07, p.y);
  wHead *= mix(1.0, rigSmoothstep(0.34, 0.22, abs(p.x - u_eyesCenter.x)), u_isFullBody);
  float headScale = mix(1.0, 0.55, u_isFullBody);
  vec2 p2 = p1 + wHead * (rotDelta(p1, u_neckPivot, u_headRot * headScale) + u_headShift * headScale);

  float dFace = length(p - u_eyesCenter) / 0.22;
  float wFace = pow(max(0.0, 1.0 - dFace * dFace), 2.0);
  vec2 p3 = p2 + wFace * u_gaze;

  float tChest = clamp((p.y - 0.54) / 0.46, 0.0, 1.0);
  float bell = sin(tChest * 3.14159265);
  float torsoBell = sin(clamp((p.y - u_neckPivot.y) / max(0.72 - u_neckPivot.y, 0.08), 0.0, 1.0) * 3.14159265);
  float breathing = mix(bell, torsoBell * 0.45, u_isFullBody);
  vec2 pFinal = p3 + vec2((p.x - 0.5) * u_breath * 0.022 * breathing, -u_breath * 0.018 * breathing);
  vec2 edge = u_tailFoldEdge.zw - u_tailFoldEdge.xy;
  bool hasEdge = length(edge) > 0.0;
  float dist = hasEdge ? dot(p - u_tailFoldEdge.xy, normalize(vec2(-edge.y, edge.x))) : 0.0;
  vec2 lastEdge = u_tailFoldEnd - u_tailFoldEdge.zw;
  if (length(lastEdge) > 0.0) {
    dist = max(dist, dot(p - u_tailFoldEdge.zw, normalize(vec2(-lastEdge.y, lastEdge.x))));
  }
  if (u_hasTail > 0.5) {
    float tailGuard = mix(1.0, rigSmoothstep(-0.02, 0.02, (p.x - u_tailGuardX) * u_tailGuardSide), step(0.5, abs(u_tailGuardSide)));
    pFinal += tailGuard * tailWeight(p, u_tailPivot, u_tailTip, hasEdge, dist) * rotDelta(p, u_tailPivot, u_tailRot) * u_tailSwayScale;
  } else if (hasEdge) {
    pFinal = mix(p, pFinal, rigSmoothstep(0.0, 0.08, -dist));
  }

  vec2 camPos = (pFinal - u_camCenter) * u_camZoom + vec2(0.5, 0.5);
  gl_Position = vec4(camPos.x * 2.0 - 1.0, 1.0 - camPos.y * 2.0, 0.0, 1.0);
}
`,rt=`
precision mediump float;
varying vec2 v_uv;
uniform sampler2D u_tex;
uniform float u_saturation;
uniform float u_hasEyes;
uniform vec4 u_eyeL;
uniform vec4 u_eyeR;
uniform vec2 u_pupilShift;

void main() {
  vec2 uv = v_uv;
  if (u_hasEyes > 0.5) {
    vec2 dL = (uv - u_eyeL.xy) / max(u_eyeL.zw * 0.86, vec2(0.001));
    float r2L = dot(dL, dL);
    if (r2L < 1.0) {
      float wL = (1.0 - r2L) * (1.0 - r2L);
      uv -= wL * u_pupilShift * u_eyeL.zw * 0.34;
    }
    vec2 dR = (uv - u_eyeR.xy) / max(u_eyeR.zw * 0.86, vec2(0.001));
    float r2R = dot(dR, dR);
    if (r2R < 1.0) {
      float wR = (1.0 - r2R) * (1.0 - r2R);
      uv -= wR * u_pupilShift * u_eyeR.zw * 0.34;
    }
  }

  vec4 texel = texture2D(u_tex, uv);
  float luma = dot(texel.rgb, vec3(0.299, 0.587, 0.114));
  vec3 rgb = mix(vec3(luma), texel.rgb, u_saturation);
  gl_FragColor = vec4(rgb, texel.a);
}
`;function nt(o,t,i,s="bust"){if(s==="full")return{cx:.5,cy:.5,zoom:t==="floating"?.96:.9};if(t==="floating")return{cx:.5,cy:.5,zoom:1};if(o==="plush"||o==="cel"||o==="pixel")return{cx:.5,cy:.5,zoom:.92};let e=o==="print"?.53:.5;return i>=64?{cx:e,cy:.45,zoom:1.18}:i>=34?{cx:e,cy:.41,zoom:1.32}:{cx:e,cy:.37,zoom:1.48}}function P(o,t,i){let s=Math.max(0,Math.min(1,(i-o)/(t-o)));return s*s*(3-2*s)}function ot(o,t,i,s){let e=(y,S,M,R)=>{let v=y-M[0],b=S-M[1],T=Math.cos(R),L=Math.sin(R);return[v*T-b*L-v,v*L+b*T-b]},r=(y,S)=>{let M=S[0]-y[0],R=S[1]-y[1],v=Math.max(Math.hypot(M,R),1e-4),b=o-y[0],T=t-y[1];return P(-.015,.055,(b*M+T*R)/v)*P(.145,.055,Math.abs((-b*R+T*M)/v))},n=r(i.ear_L.pivot,i.ear_L.tip),l=r(i.ear_R.pivot,i.ear_R.tip),f=e(o,t,i.ear_L.pivot,s.earRotL),p=e(o,t,i.ear_R.pivot,s.earRotR),E=o+n*f[0]+l*p[0],m=t+n*f[1]+l*p[1],[c,h]=i.neck_pivot,[g,a]=i.eyes_center,d=i.tail?.55:1,_=d*(i.head_shift_scale??1),x=e(E,m,i.neck_pivot,s.headRot*d),w=P(h+.09,h-.07,t)*(i.tail?P(.34,.22,Math.abs(o-g)):1),k=Math.pow(Math.max(0,1-(Math.hypot(o-g,t-a)/.22)**2),2),C=E+w*(x[0]+s.headDx*_)+k*s.gazeX,D=m+w*(x[1]+s.headDy*_)+k*s.gazeY,G=Math.max(0,Math.min(1,(t-.54)/.46)),X=Math.max(0,Math.min(1,(t-h)/Math.max(.72-h,.08))),F=i.tail?Math.sin(X*Math.PI)*.45:Math.sin(G*Math.PI);C+=(o-.5)*s.breath*.022*F,D-=s.breath*.018*F;let A;if(i.tail?.fold_edge){let[y,S,M]=i.tail.fold_edge,R=(v,b)=>{let T=b[0]-v[0],L=b[1]-v[1];return(T*(t-v[1])-L*(o-v[0]))/Math.hypot(T,L)};if(A=R(y,S),M&&(A=Math.max(A,R(S,M))),i.eyes_closed){let v=P(0,.08,-A);return[o+v*(C-o),t+v*(D-t)]}}if(i.tail&&!i.eyes_closed){let{pivot:y,tip:S}=i.tail,M=S[0]-y[0],R=S[1]-y[1],v=Math.max(Math.hypot(M,R),1e-4),b=o-y[0],T=t-y[1],L=(b*M+T*R)/v,N=P(.105,.045,Math.abs((-b*R+T*M)/v));A!==void 0&&(N=P(0,.04,A),L=Math.hypot(b,T));let O=(i.tail.guard_side?P(-.02,.02,(o-(i.tail.guard_x??0))*i.tail.guard_side):1)*P(.015,.12,L)*N*(1-P(v+.08,v+.16,L)),j=e(o,t,y,s.tailRot),[it,at]=i.tail.sway_scale??[1,1];C+=O*j[0]*it,D+=O*j[1]*at}return[C,D]}function W(o){let t=o.replace("#","");return[parseInt(t.slice(0,2),16),parseInt(t.slice(2,4),16),parseInt(t.slice(4,6),16)]}function V([o,t,i],s){let e=.299*o+.587*t+.114*i;return[Math.round(e+(o-e)*s),Math.round(e+(t-e)*s),Math.round(e+(i-e)*s)]}var I=class o{static instance=null;static viewportObserver;static viewportListeners=new WeakMap;static observeHost(t,i){return typeof IntersectionObserver>"u"?(i(!0),()=>{}):(this.viewportObserver??=new IntersectionObserver(s=>{for(let e of s)this.viewportListeners.get(e.target)?.(e.isIntersecting)}),this.viewportListeners.set(t,i),this.viewportObserver.observe(t),()=>{this.viewportObserver?.unobserve(t),this.viewportListeners.delete(t)})}static getInstance(){return o.instance||(o.instance=new o),o.instance}glCanvas;gl=null;program=null;indexCount=0;uniforms={};textures=new Map;contextLost=!1;constructor(){this.glCanvas=document.createElement("canvas"),this.glCanvas.width=512,this.glCanvas.height=512,this.glCanvas.addEventListener("webglcontextlost",t=>{t.preventDefault(),this.contextLost=!0,this.textures.clear()}),this.glCanvas.addEventListener("webglcontextrestored",()=>{this.contextLost=!1,this.initGL()}),this.initGL()}getStats(){let t=this.isWebGLActive();return{contextCount:t?1:0,textureCount:this.textures.size,webglActive:t}}isWebGLActive(){return this.gl!==null&&this.program!==null&&!this.contextLost}initGL(){let t=this.glCanvas.getContext("webgl",{alpha:!0,premultipliedAlpha:!0,antialias:!0,preserveDrawingBuffer:!0});if(!t)return;let i=(h,g)=>{let a=t.createShader(h);return a?(t.shaderSource(a,g),t.compileShader(a),t.getShaderParameter(a,t.COMPILE_STATUS)?a:(t.deleteShader(a),null)):null},s=i(t.VERTEX_SHADER,st),e=i(t.FRAGMENT_SHADER,rt);if(!s||!e)return;let r=t.createProgram();if(!r)return;if(t.attachShader(r,s),t.attachShader(r,e),t.linkProgram(r),!t.getProgramParameter(r,t.LINK_STATUS)){t.deleteProgram(r);return}let n=24,l=[];for(let h=0;h<=n;h++)for(let g=0;g<=n;g++)l.push(g/n,h/n);let f=[];for(let h=0;h<n;h++)for(let g=0;g<n;g++){let a=h*(n+1)+g,d=a+1,_=a+(n+1),x=_+1;f.push(a,d,_,d,x,_)}let p=t.createBuffer();t.bindBuffer(t.ARRAY_BUFFER,p),t.bufferData(t.ARRAY_BUFFER,new Float32Array(l),t.STATIC_DRAW);let E=t.createBuffer();t.bindBuffer(t.ELEMENT_ARRAY_BUFFER,E),t.bufferData(t.ELEMENT_ARRAY_BUFFER,new Uint16Array(f),t.STATIC_DRAW),t.useProgram(r);let m=t.getAttribLocation(r,"a_uv");t.enableVertexAttribArray(m),t.vertexAttribPointer(m,2,t.FLOAT,!1,0,0);let c=["u_breath","u_headRot","u_headShift","u_earRotL","u_earRotR","u_gaze","u_neckPivot","u_eyesCenter","u_earPivotL","u_earTipL","u_earPivotR","u_earTipR","u_hasTail","u_tailPivot","u_tailTip","u_tailRot","u_tailGuardX","u_tailGuardSide","u_tailFoldEdge","u_tailFoldEnd","u_tailSwayScale","u_isFullBody","u_camCenter","u_camZoom","u_saturation","u_hasEyes","u_eyeL","u_eyeR","u_pupilShift","u_tex"];for(let h of c)this.uniforms[h]=t.getUniformLocation(r,h);t.disable(t.BLEND),t.clearColor(0,0,0,0),this.gl=t,this.program=r,this.indexCount=f.length}getOrUploadTexture(t,i,s){let e=this.gl;if(!e)return null;let r=this.textures.get(t);if(r)return r;let n=e.createTexture();return n?(e.bindTexture(e.TEXTURE_2D,n),e.pixelStorei(e.UNPACK_FLIP_Y_WEBGL,0),e.pixelStorei(e.UNPACK_PREMULTIPLY_ALPHA_WEBGL,1),e.texParameteri(e.TEXTURE_2D,e.TEXTURE_WRAP_S,e.CLAMP_TO_EDGE),e.texParameteri(e.TEXTURE_2D,e.TEXTURE_WRAP_T,e.CLAMP_TO_EDGE),e.texImage2D(e.TEXTURE_2D,0,e.RGBA,e.RGBA,e.UNSIGNED_BYTE,i),s?e.texParameteri(e.TEXTURE_2D,e.TEXTURE_MIN_FILTER,e.NEAREST):!(i.naturalWidth&i.naturalWidth-1)&&!(i.naturalHeight&i.naturalHeight-1)?(e.generateMipmap(e.TEXTURE_2D),e.texParameteri(e.TEXTURE_2D,e.TEXTURE_MIN_FILTER,e.LINEAR_MIPMAP_LINEAR)):e.texParameteri(e.TEXTURE_2D,e.TEXTURE_MIN_FILTER,e.LINEAR),e.texParameteri(e.TEXTURE_2D,e.TEXTURE_MAG_FILTER,s?e.NEAREST:e.LINEAR),this.textures.set(t,n),n):null}renderToCanvas(t,i,s,e,r,n,l,f,p="bust"){let E=Math.min(2,window.devicePixelRatio||1),m=Math.max(16,Math.round(f*E));(t.width!==m||t.height!==m)&&(t.width=m,t.height=m);let c=t.getContext("2d");if(!c)return;c.imageSmoothingEnabled=r!=="pixel";let h=nt(r,n,f,p);if(c.clearRect(0,0,m,m),this.isWebGLActive()&&this.gl&&this.program){let a=this.gl,d=this.getOrUploadTexture(i,s,r==="pixel");if(d){let _=Math.min(512,Math.max(64,m));(this.glCanvas.width!==_||this.glCanvas.height!==_)&&(this.glCanvas.width=_,this.glCanvas.height=_),a.viewport(0,0,_,_),a.clear(a.COLOR_BUFFER_BIT),a.useProgram(this.program),a.uniform1f(this.uniforms.u_breath,l.breath),a.uniform1f(this.uniforms.u_headRot,l.headRot);let x=e.head_shift_scale??1;a.uniform2f(this.uniforms.u_headShift,l.headDx*x,l.headDy*x),a.uniform1f(this.uniforms.u_earRotL,l.earRotL),a.uniform1f(this.uniforms.u_earRotR,l.earRotR),a.uniform2f(this.uniforms.u_gaze,l.gazeX,l.gazeY),a.uniform2f(this.uniforms.u_neckPivot,e.neck_pivot[0],e.neck_pivot[1]),a.uniform2f(this.uniforms.u_eyesCenter,e.eyes_center[0],e.eyes_center[1]),a.uniform2f(this.uniforms.u_earPivotL,e.ear_L.pivot[0],e.ear_L.pivot[1]),a.uniform2f(this.uniforms.u_earTipL,e.ear_L.tip[0],e.ear_L.tip[1]),a.uniform2f(this.uniforms.u_earPivotR,e.ear_R.pivot[0],e.ear_R.pivot[1]),a.uniform2f(this.uniforms.u_earTipR,e.ear_R.tip[0],e.ear_R.tip[1]),a.uniform1f(this.uniforms.u_hasTail,e.tail&&!e.eyes_closed?1:0),a.uniform1f(this.uniforms.u_isFullBody,p==="full"?1:0),a.uniform2f(this.uniforms.u_tailPivot,e.tail?.pivot[0]??0,e.tail?.pivot[1]??0),a.uniform2f(this.uniforms.u_tailTip,e.tail?.tip[0]??0,e.tail?.tip[1]??0),a.uniform1f(this.uniforms.u_tailRot,l.tailRot),a.uniform1f(this.uniforms.u_tailGuardX,e.tail?.guard_x??0),a.uniform1f(this.uniforms.u_tailGuardSide,e.tail?.guard_side??0);let w=e.tail?.fold_edge;a.uniform4f(this.uniforms.u_tailFoldEdge,w?.[0][0]??0,w?.[0][1]??0,w?.[1][0]??0,w?.[1][1]??0);let k=w?.[2]??w?.[1];a.uniform2f(this.uniforms.u_tailFoldEnd,k?.[0]??0,k?.[1]??0),a.uniform2f(this.uniforms.u_tailSwayScale,e.tail?.sway_scale?.[0]??1,e.tail?.sway_scale?.[1]??1),a.uniform2f(this.uniforms.u_camCenter,h.cx,h.cy),a.uniform1f(this.uniforms.u_camZoom,h.zoom),a.uniform1f(this.uniforms.u_saturation,l.saturation);let C=!e.eyes_closed&&e.calibrated&&e.eye_L&&e.eye_R;a.uniform1f(this.uniforms.u_hasEyes,C?1:0),C&&e.eye_L&&e.eye_R&&(a.uniform4f(this.uniforms.u_eyeL,e.eye_L.center[0],e.eye_L.center[1],e.eye_L.rx,e.eye_L.ry),a.uniform4f(this.uniforms.u_eyeR,e.eye_R.center[0],e.eye_R.center[1],e.eye_R.rx,e.eye_R.ry)),a.uniform2f(this.uniforms.u_pupilShift,l.pupilX,l.pupilY),a.uniform1i(this.uniforms.u_tex,0),a.activeTexture(a.TEXTURE0),a.bindTexture(a.TEXTURE_2D,d),a.drawElements(a.TRIANGLES,this.indexCount,a.UNSIGNED_SHORT,0),c.drawImage(this.glCanvas,0,0,_,_,0,0,m,m),this.drawEyelids(c,e,r,h,l,m,f,!0);return}}c.save(),c.translate(m*.5,m*.5),c.rotate(l.headRot*.5),c.translate(-m*.5,-m*.5);let g=h.zoom*m;c.drawImage(s,m*.5-h.cx*g,m*.5-h.cy*g,g,g),this.drawEyelids(c,e,r,h,l,m,f,!1),c.restore()}drawEyelids(t,i,s,e,r,n,l,f){if(i.eyes_closed||!i.calibrated||!i.eye_L||!i.eye_R||l<20)return;let p=Math.max(0,Math.min(1,r.eyelidClosure)),E=[i.eye_L,i.eye_R],m=(c,h)=>{let[g,a]=f?ot(c,h,i,r):[c,h];return[((g-e.cx)*e.zoom+.5)*n,((a-e.cy)*e.zoom+.5)*n]};for(let c of E){let[h,g]=m(...c.center),a=c.rx*e.zoom*n*1.05,d=c.ry*e.zoom*n*1.06,_=c.tilt_deg*Math.PI/180+(f?r.headRot*(i.tail?.55:1):0);if(t.save(),t.globalCompositeOperation="source-atop",p>.02&&c.socket&&(t.beginPath(),c.socket.forEach((x,w)=>{let[k,C]=m(...x);w===0?t.moveTo(k,C):t.lineTo(k,C)}),t.closePath(),t.clip()),t.translate(h,g),t.rotate(_),p>.02){let[x,w,k]=V(W(c.lid_top_hex),r.saturation),[C,D,G]=V(W(c.lid_bottom_hex),r.saturation);if(!c.socket){t.beginPath();let y=32;for(let S=0;S<=y;S++){let M=Math.PI*2*S/y,R=Math.cos(M)*a,v=c.ry/c.rx>=.72?1:.85+.15*Math.sin(M)*Math.sin(M),b=Math.sin(M)*d*v;S===0?t.moveTo(R,b):t.lineTo(R,b)}t.closePath(),t.clip()}let X=p>=.92?d*1.2:(-1.05+2.15*p)*d,F=t.createLinearGradient(0,-d*1.1,0,Math.max(-d*.5,X));F.addColorStop(0,`rgb(${x}, ${w}, ${k})`),F.addColorStop(1,`rgb(${C}, ${D}, ${G})`),t.fillStyle=F,t.beginPath(),t.moveTo(-a*1.2,-d*1.3),t.lineTo(a*1.2,-d*1.3);for(let y=20;y>=0;y--){let S=-1+2*y/20,M=S*a*1.1,R=.16*(1-S*S)*d*p;t.lineTo(M,X+R)}t.closePath(),t.fill();let A=Math.max(0,Math.min(1,(p-.18)/.42));if(A>.03){let[y,S,M]=W(c.crease_hex);t.strokeStyle=`rgba(${y}, ${S}, ${M}, ${(A*.92).toFixed(3)})`,t.lineCap="round",t.lineJoin="round",t.lineWidth=Math.max(1.2,(s==="print"?3:2.3)*(n/320)),t.beginPath();let R=s==="planar"?3:16;for(let v=0;v<=R;v++){let b=-1+2*v/R,T=b*a*.78,L;r.lidMode==="happy"?L=(-.24+.44*b*b)*d:r.lidMode==="serene"?L=(.28-.3*b*b)*d:(L=X+.16*(1-b*b)*d*p,c.socket&&(L=Math.min(L,(.28-.3*b*b)*d))),v===0?t.moveTo(T,L):t.lineTo(T,L)}t.stroke()}}else{let x=Math.max(1.1,1.8*(n/320));t.fillStyle="rgba(255, 253, 246, 0.72)",t.beginPath(),t.arc(-a*.18+r.pupilX*a*.24,-d*.2+r.pupilY*d*.2,x,0,Math.PI*2),t.fill()}t.restore()}}};var lt=new Set(["idle","working","focus_dnd","travel_shield","celebrate"]);function H(o){if(!o)return"idle";let t=o.trim().toLowerCase();return t==="resting"?"focus_dnd":lt.has(t)?t:"idle"}var u=Math.PI/180,Z=1500,B=class{baseState="idle";activeState="idle";celebrateStartMs=-1;onCelebrateEnd;phaseOffset=Math.random()*Math.PI*2;nextBlinkMs=900+Math.random()*2400;blinkStartMs=-1;doubleBlinkPending=!1;nextEarFlickMs=1400+Math.random()*2800;earFlickStartMs=-1;earFlickSide="L";nextSaccadeMs=1200+Math.random()*2e3;saccadeTargetX=0;saccadeTargetY=0;cur={tailRot:0,breath:0,headRot:0,headDx:0,headDy:0,earRotL:0,earRotR:0,gazeX:0,gazeY:0,pupilX:0,pupilY:0,eyelidClosure:0,lidMode:"blink",saturation:1};pointerX=0;pointerY=0;pointerWeight=0;constructor(t){this.onCelebrateEnd=t}setState(t,i){let s=this.activeState;return t==="celebrate"?(this.activeState="celebrate",this.celebrateStartMs=i,{from:s,to:"celebrate"}):(this.baseState=t,this.activeState=t,this.celebrateStartMs=-1,s===t?null:{from:s,to:t})}setPointer(t,i,s=1){this.pointerX=Math.max(-1,Math.min(1,t)),this.pointerY=Math.max(-1,Math.min(1,i)),this.pointerWeight=Math.max(0,Math.min(1,s))}sampleStaticPose(){switch(this.activeState){case"focus_dnd":return{tailRot:0,breath:0,headRot:-3*u,headDx:0,headDy:.015,earRotL:4.8*u,earRotR:-4.8*u,gazeX:0,gazeY:0,pupilX:0,pupilY:0,eyelidClosure:1,lidMode:"serene",saturation:.74};case"celebrate":return{tailRot:0,breath:.8,headRot:3.4*u,headDx:0,headDy:-.024,earRotL:-5.5*u,earRotR:5.5*u,gazeX:0,gazeY:0,pupilX:0,pupilY:-.15,eyelidClosure:1,lidMode:"happy",saturation:1.05};case"travel_shield":return{tailRot:0,breath:0,headRot:0,headDx:0,headDy:-.01,earRotL:-4.2*u,earRotR:4.2*u,gazeX:0,gazeY:0,pupilX:0,pupilY:0,eyelidClosure:0,lidMode:"blink",saturation:1};default:return{tailRot:0,breath:0,headRot:0,headDx:0,headDy:0,earRotL:0,earRotR:0,gazeX:0,gazeY:0,pupilX:0,pupilY:0,eyelidClosure:0,lidMode:"blink",saturation:1}}}step(t,i){let s=Math.min(.05,Math.max(.001,i));this.activeState==="celebrate"&&this.celebrateStartMs>=0&&t-this.celebrateStartMs>=Z&&(this.activeState=this.baseState,this.celebrateStartMs=-1,this.onCelebrateEnd?.());let e=t*.001+this.phaseOffset,r=this.computeTargetPose(t,e),n=1-Math.exp(-8.5*s),l=1-Math.exp(-13*s),f=1-Math.exp(-24*s),p=1-Math.exp(-6.5*s);return this.cur.tailRot+=(r.tailRot-this.cur.tailRot)*n,this.cur.breath+=(r.breath-this.cur.breath)*n,this.cur.headRot+=(r.headRot-this.cur.headRot)*n,this.cur.headDx+=(r.headDx-this.cur.headDx)*n,this.cur.headDy+=(r.headDy-this.cur.headDy)*n,this.cur.earRotL+=(r.earRotL-this.cur.earRotL)*n,this.cur.earRotR+=(r.earRotR-this.cur.earRotR)*n,this.cur.gazeX+=(r.gazeX-this.cur.gazeX)*n,this.cur.gazeY+=(r.gazeY-this.cur.gazeY)*n,this.cur.pupilX+=(r.pupilX-this.cur.pupilX)*l,this.cur.pupilY+=(r.pupilY-this.cur.pupilY)*l,this.cur.eyelidClosure+=(r.eyelidClosure-this.cur.eyelidClosure)*f,r.eyelidClosure===0&&this.cur.eyelidClosure<.035&&(this.cur.eyelidClosure=0),this.cur.saturation+=(r.saturation-this.cur.saturation)*p,this.cur.lidMode=r.lidMode,{...this.cur}}sampleBlink(t){if(this.blinkStartMs<0&&t>=this.nextBlinkMs&&(this.blinkStartMs=t),this.blinkStartMs<0)return 0;let i=t-this.blinkStartMs,s=125,e=175,r=s+e;if(i>=r)return this.blinkStartMs=-1,this.doubleBlinkPending?(this.doubleBlinkPending=!1,this.nextBlinkMs=t+165):(this.doubleBlinkPending=Math.random()<.18,this.nextBlinkMs=t+2800+Math.random()*2800),0;if(i<s){let l=i/s;return l*l*(3-2*l)}let n=(i-s)/e;return 1-n*n*(3-2*n)}sampleEarFlick(t){if(this.earFlickStartMs<0&&t>=this.nextEarFlickMs&&(this.earFlickStartMs=t,this.earFlickSide=Math.random()<.5?"L":"R"),this.earFlickStartMs<0)return{l:0,r:0};let i=t-this.earFlickStartMs,s=420;if(i>=s)return this.earFlickStartMs=-1,this.nextEarFlickMs=t+3e3+Math.random()*2800,{l:0,r:0};let e=Math.sin(i/s*Math.PI)*4.8*u;return this.earFlickSide==="L"?{l:e,r:0}:{l:0,r:-e}}sampleIdleSaccade(t){return t>=this.nextSaccadeMs&&(Math.abs(this.saccadeTargetX)>.15||Math.abs(this.saccadeTargetY)>.15?(this.saccadeTargetX=(Math.random()-.5)*.16,this.saccadeTargetY=(Math.random()-.5)*.1,this.nextSaccadeMs=t+1600+Math.random()*2200):(this.saccadeTargetX=(Math.random()<.5?-1:1)*(.35+Math.random()*.25),this.saccadeTargetY=(Math.random()-.5)*.24,this.nextSaccadeMs=t+1100+Math.random()*1400)),{x:this.saccadeTargetX,y:this.saccadeTargetY}}computeTargetPose(t,i){let s=this.pointerWeight,e=this.pointerX*3.8*u*s,r=this.pointerX*.014*s,n=this.pointerY*.01*s,l=this.pointerX*.01*s,f=this.pointerY*.007*s,p=this.pointerX*.85*s,E=this.pointerY*.65*s;if(this.activeState==="celebrate"){let a=Math.min(1,Math.max(0,(t-this.celebrateStartMs)/Z)),d=Math.sin(a*Math.PI),_=Math.sin(a*Math.PI*2)*d,x=Math.sin(Math.min(1,a*2)*Math.PI),w=a<.12?a/.12:a<=.8?1:Math.max(0,(1-a)/.2);return{tailRot:.18*Math.sin(i*5),breath:1.1*d,headRot:4.5*u*_+1.4*u*d,headDx:.008*_,headDy:-.032*d,earRotL:-6.2*u*x,earRotR:6.2*u*x,gazeX:0,gazeY:-.005*d,pupilX:0,pupilY:-.2*d,eyelidClosure:w,lidMode:"happy",saturation:1.05}}if(this.activeState==="focus_dnd"){let a=i*Math.PI*2/6.4;return{tailRot:.03*Math.sin(a),breath:1.25*Math.sin(a),headRot:-3.2*u+.85*u*Math.sin(a),headDx:0,headDy:.016-.006*Math.sin(a),earRotL:4.8*u+.7*u*Math.sin(a),earRotR:-4.8*u-.7*u*Math.sin(a),gazeX:0,gazeY:0,pupilX:0,pupilY:.2,eyelidClosure:1,lidMode:"serene",saturation:.74}}let m=this.sampleBlink(t),c=this.sampleEarFlick(t);if(this.activeState==="working"){let a=i*Math.PI*2/2.6,d=Math.sin(a*.75)*.65,_=Math.sin(a*1.5)*.008;return{tailRot:.13*Math.sin(a*1.8),breath:.85*Math.sin(a),headRot:2*u*Math.sin(a*.75)+e*.6,headDx:.006*Math.sin(a*.75)+r*.6,headDy:_-.006+n*.6,earRotL:-3.2*u+1.4*u*Math.sin(a)+c.l*.6,earRotR:3.2*u-1.4*u*Math.sin(a)+c.r*.6,gazeX:.008*Math.sin(a*.75)+l*.6,gazeY:.003*Math.cos(a*1.5)+f*.6,pupilX:s>.2?d*(1-s*.7)+p:d,pupilY:.12*Math.cos(a*1.5)+E*.7,eyelidClosure:m,lidMode:"blink",saturation:1}}if(this.activeState==="travel_shield"){let a=i*Math.PI*2/3.8,d=Math.sin(a*.8)*.6;return{tailRot:.05*Math.sin(a),breath:.75*Math.sin(a),headRot:1.4*u*Math.sin(a*.8)+e*.5,headDx:.005*Math.sin(a*.8)+r*.5,headDy:-.01-.005*Math.sin(a)+n*.4,earRotL:-4.2*u+3.4*u*Math.sin(a*1.3),earRotR:4.2*u-3.4*u*Math.cos(a*1.3),gazeX:.007*Math.sin(a*.8)+l*.6,gazeY:f*.5,pupilX:s>.2?d*(1-s*.7)+p:d,pupilY:E*.6,eyelidClosure:m,lidMode:"blink",saturation:1}}let h=i*Math.PI*2/4.2,g=this.sampleIdleSaccade(t);return{tailRot:.08*Math.sin(h),breath:Math.sin(h),headRot:2.2*u*Math.sin(h*.65-.4)+.6*u*Math.sin(h*1.3)+e,headDx:.005*Math.sin(h*.65)+r,headDy:-.012*Math.sin(h)+n,earRotL:c.l+1.5*u*Math.sin(h-.8),earRotR:c.r-1.5*u*Math.sin(h-.3),gazeX:g.x*.007+l,gazeY:g.y*.005+f,pupilX:g.x*(1-s*.85)+p,pupilY:g.y*(1-s*.85)+E,eyelidClosure:m,lidMode:"blink",saturation:1}}};var K=`
[hidden] {
  display: none !important;
}

:host {
  display: inline-block;
  position: relative;
  flex: none;
  line-height: 0;
  vertical-align: middle;
  user-select: none;
  -webkit-user-select: none;
  --dh-accent: var(--accent, #2d6b58);
  --dh-accent-soft: var(--accent-bg, var(--inset, #edf4e9));
  --dh-border: var(--border2, var(--hairline-strong, #c7d4c1));
  --dh-amber: var(--amber, #9a6700);
  --dh-surface: var(--surface, #ffffff);
  --dh-size: 40px;
  width: var(--dh-size);
  height: var(--dh-size);
}

.stage {
  position: relative;
  width: 100%;
  height: 100%;
  display: grid;
  place-items: center;
}

.ring-svg {
  position: absolute;
  inset: -4px;
  width: calc(100% + 8px);
  height: calc(100% + 8px);
  pointer-events: none;
  overflow: visible;
  z-index: 3;
}

.stage[data-ring="false"] .ring-svg,
.stage[data-shape="floating"] .ring-svg {
  opacity: 0;
}

.ring-working-arc {
  fill: none;
  stroke: var(--dh-accent);
  stroke-width: 2.2;
  stroke-linecap: round;
  stroke-dasharray: 44 220;
  opacity: 0;
  transform-origin: 50% 50%;
  transition: opacity 0.25s ease;
}

.ring-halo {
  fill: none;
  stroke: var(--dh-accent);
  stroke-width: 1.8;
  opacity: 0;
  transform-origin: 50% 50%;
}

.ring-dnd {
  fill: none;
  stroke: var(--dh-border);
  stroke-width: 1.6;
  stroke-dasharray: 5 5;
  opacity: 0;
  transition: opacity 0.25s ease;
}

.ring-shield-outer {
  fill: none;
  stroke: var(--dh-accent);
  stroke-width: 1.5;
  opacity: 0;
  transition: opacity 0.25s ease;
}

.ring-shield-ticks {
  fill: none;
  stroke: var(--dh-amber);
  stroke-width: 1.6;
  stroke-linecap: round;
  opacity: 0;
  transition: opacity 0.25s ease;
}

.ring-celebrate-arc {
  fill: none;
  stroke: var(--dh-amber);
  stroke-width: 2.2;
  stroke-linecap: round;
  stroke-dasharray: 314;
  stroke-dashoffset: 314;
  opacity: 0;
  transform-origin: 50% 50%;
}

.sparks {
  opacity: 0;
  transform-origin: 50% 50%;
}

.spark {
  fill: var(--dh-amber);
}
.spark.jade {
  fill: var(--dh-accent);
}

.viewport {
  position: relative;
  width: 100%;
  height: 100%;
  z-index: 2;
  overflow: hidden;
  border-radius: 50%;
  background: var(--dh-accent-soft);
  border: 1.5px solid var(--dh-border);
  box-sizing: border-box;
  transform: translateZ(0);
  transition: border-color 0.25s ease, background-color 0.25s ease;
}

.stage[data-state="working"][data-ring="true"] .viewport,
.stage[data-state="travel_shield"][data-ring="true"] .viewport {
  border-color: var(--dh-accent);
}

.stage[data-state="focus_dnd"][data-ring="true"] .viewport {
  border-color: transparent;
}

.stage[data-shape="floating"] .viewport {
  border-radius: 0;
  overflow: visible;
  background: transparent;
  border-color: transparent;
}

.stage[data-state="working"][data-ring="true"] .ring-working-arc {
  opacity: 0.92;
  animation: dhOrbitSpin 7.5s linear infinite;
}
.stage[data-state="working"][data-ring="true"] .ring-halo {
  animation: dhHaloPulse 2.4s ease-out infinite;
}

.stage[data-state="focus_dnd"][data-ring="true"] .ring-dnd {
  opacity: 0.92;
}

.stage[data-state="travel_shield"][data-ring="true"] .ring-shield-outer {
  opacity: 0.52;
}
.stage[data-state="travel_shield"][data-ring="true"] .ring-shield-ticks {
  opacity: 0.88;
}

.stage[data-state="celebrate"] .ring-svg {
  opacity: 1;
}
.stage[data-state="celebrate"] .ring-celebrate-arc {
  opacity: 1;
  animation: dhCelebrateSweep 1.45s cubic-bezier(0.22, 1, 0.36, 1) forwards;
}
.stage[data-state="celebrate"] .sparks {
  animation: dhSparksBloom 1.45s cubic-bezier(0.22, 1, 0.36, 1) forwards;
}

.layer-canvas,
.layer-img {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  display: block;
  pointer-events: none;
}

.layer-img {
  object-fit: cover;
  object-position: 50% 45%;
}

.stage[data-shape="medallion"][data-engine="static"] .layer-img {
  transform: var(--dh-portrait-transform, scale(1.18) translateY(3%));
}

.stage[data-shape="floating"] .layer-img {
  object-fit: contain;
  object-position: 50% 50%;
  transform: none;
}

.stage[data-variant="full"][data-engine="static"] .layer-img {
  object-fit: contain;
  object-position: center;
  transform: scale(0.9);
}

.stage[data-variant="full"][data-shape="floating"][data-engine="static"] .layer-img {
  transform: scale(0.96);
}

.stage[data-engine="static"][data-state="focus_dnd"] .layer-img {
  filter: saturate(0.72);
}

.stage[data-engine="static"][data-motion="on"]:not([data-state="focus_dnd"]) .viewport {
  animation: dhStaticFloat 5s ease-in-out infinite;
}

.badge-ne {
  position: absolute;
  top: -2px;
  right: -2px;
  width: 30%;
  height: 30%;
  min-width: 14px;
  min-height: 14px;
  max-width: 24px;
  max-height: 24px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  background: var(--dh-surface);
  border: 1.5px solid var(--dh-border);
  color: var(--dh-accent);
  z-index: 4;
  opacity: 0;
  transform: scale(0.7);
  transition: opacity 0.22s ease, transform 0.28s cubic-bezier(0.34, 1.56, 0.64, 1);
  pointer-events: none;
  box-shadow: 0 2px 6px rgba(16, 24, 20, 0.12);
}

.badge-ne svg {
  width: 66%;
  height: 66%;
  display: block;
}

.stage[data-compact="true"] .badge-ne {
  display: none;
}

.stage[data-state="focus_dnd"] .badge-ne[data-kind="dnd"],
.stage[data-state="travel_shield"] .badge-ne[data-kind="shield"] {
  opacity: 1;
  transform: scale(1);
}

.badge-ne[data-kind="shield"] {
  border-color: var(--dh-accent);
  background: var(--dh-accent-soft);
}

@keyframes dhOrbitSpin {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}

@keyframes dhHaloPulse {
  0% { opacity: 0.55; transform: scale(0.95); }
  100% { opacity: 0; transform: scale(1.18); }
}

@keyframes dhCelebrateSweep {
  0% { stroke-dashoffset: 314; opacity: 0.2; }
  30% { opacity: 1; }
  85% { stroke-dashoffset: 0; opacity: 0.9; }
  100% { stroke-dashoffset: -40; opacity: 0; }
}

@keyframes dhSparksBloom {
  0% { opacity: 0; transform: scale(0.84) rotate(-8deg); }
  28% { opacity: 1; transform: scale(1.04) rotate(0deg); }
  78% { opacity: 0.9; transform: scale(1.08) rotate(6deg); }
  100% { opacity: 0; transform: scale(1.14) rotate(10deg); }
}

@keyframes dhStaticFloat {
  0%, 100% { transform: translateY(0); }
  50% { transform: translateY(-2px); }
}

.stage[data-motion="off"] *,
.stage[data-motion="reduced"] .ring-working-arc,
.stage[data-motion="reduced"] .ring-halo,
.stage[data-motion="reduced"] .viewport {
  animation: none !important;
}

@media (prefers-reduced-motion: reduce) {
  .ring-working-arc,
  .ring-halo,
  .ring-celebrate-arc,
  .sparks,
  .viewport {
    animation: none !important;
  }
}
`;var ht="/companions",J=new Map,$=new Map,z={x:0,y:0,active:!1},Q=!1;function ct(){Q||typeof window>"u"||(Q=!0,window.addEventListener("pointermove",o=>{z.x=o.clientX,z.y=o.clientY,z.active=!0},{passive:!0}),window.addEventListener("pointerleave",()=>{z.active=!1},{passive:!0}))}function dt(o){let t=o.replace(/\/$/,""),i=J.get(t);return i||(i=fetch(`${t}/manifest.json`).then(s=>{if(!s.ok)throw new Error(`manifest HTTP ${s.status}`);return s.json()}).catch(s=>{J.delete(t);throw s}),J.set(t,i)),i}var U=[120,300,700];function et(o,t){if(t<=0)return o;let i=o.includes("?")?"&":"?";return`${o}${i}retry=${t}`}function tt(o){let t=$.get(o);return t||(t=new Promise((i,s)=>{let e=r=>{let n=new Image;n.crossOrigin="anonymous",n.decoding="async",n.onload=()=>i(n),n.onerror=()=>{r<U.length?window.setTimeout(()=>e(r+1),U[r]):($.delete(o),s(new Error(`Image load failed: ${o}`)))},n.src=et(o,r)};e(0)}),$.set(o,t)),t}var ut=`
<style>${K}</style>
<div class="stage" data-state="idle" data-ring="true" data-shape="medallion" data-engine="rig" data-motion="on" data-compact="false">
  <div class="viewport">
    <canvas class="layer-canvas" hidden></canvas>
    <img class="layer-img" hidden alt="" draggable="false" decoding="async" />
  </div>

  <svg class="ring-svg" viewBox="0 0 108 108" aria-hidden="true">
    <circle class="ring-dnd" cx="54" cy="54" r="50" />
    <circle class="ring-shield-outer" cx="54" cy="54" r="53" />
    <g class="ring-shield-ticks">
      <path d="M54 0.5V4.5M54 103.5V107.5M0.5 54H4.5M103.5 54H107.5" />
    </g>
    <circle class="ring-halo" cx="54" cy="54" r="50" />
    <circle class="ring-working-arc" cx="54" cy="54" r="50" />
    <circle class="ring-celebrate-arc" cx="54" cy="54" r="50" />
    <g class="sparks">
      <path class="spark" d="M16 14 L18 19 L23 21 L18 23 L16 28 L14 23 L9 21 L14 19 Z" />
      <path class="spark jade" d="M92 12 L93.6 16 L97.5 17.5 L93.6 19 L92 23 L90.4 19 L86.5 17.5 L90.4 16 Z" />
      <path class="spark" d="M95 82 L96.4 85.4 L99.8 86.8 L96.4 88.2 L95 91.6 L93.6 88.2 L90.2 86.8 L93.6 85.4 Z" />
      <path class="spark jade" d="M13 80 L14.5 83.2 L17.8 84.7 L14.5 86.2 L13 89.5 L11.5 86.2 L8.2 84.7 L11.5 83.2 Z" />
    </g>
  </svg>

  <span class="badge-ne" data-kind="dnd" aria-hidden="true">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M19 14.5A7.5 7.5 0 0 1 9.5 5a7.5 7.5 0 1 0 9.5 9.5Z" />
    </svg>
  </span>
  <span class="badge-ne" data-kind="shield" aria-hidden="true">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M12 3 19 6v5.5c0 4.2-2.9 7.5-7 9.5-4.1-2-7-5.3-7-9.5V6l7-3Z" />
      <path d="m9.2 12.2 2 2 3.8-4.2" />
    </svg>
  </span>
</div>
`,q=class extends HTMLElement{static get observedAttributes(){return["animal","art-style","style-name","variant","pose","state","size","ring","shape","engine","motion","asset-base","rive-src"]}static getEngineStats(){return I.getInstance().getStats()}root;stageEl;canvasEl;imgEl;sm;riveAdapter=null;manifest=null;portrait=null;loadedImg=null;loadedImgUrl="";activeEngine="static";rafId=0;lastTs=0;visible=!1;stopObserving;reducedMql=null;fpsAvg=0;frameTimeAvg=0;loadSeq=0;celebrateTimer=0;constructor(){super(),this.root=this.attachShadow({mode:"open"}),this.root.innerHTML=ut,this.stageEl=this.root.querySelector(".stage"),this.canvasEl=this.root.querySelector(".layer-canvas"),this.imgEl=this.root.querySelector(".layer-img"),this.sm=new B(()=>{this.stageEl.dataset.state=this.sm.activeState,this.dispatchEvent(new CustomEvent("dh-celebrate-end",{bubbles:!0,composed:!0,detail:{animal:this.animal,artStyle:this.artStyle,restored:this.sm.activeState}})),this.variant==="full"&&this.pose==="auto"?this.hydrate():this.activeEngine==="webp-seq"&&this.applyWebpSeqSrc()})}get animal(){return(this.getAttribute("animal")||"aby").trim().toLowerCase()}set animal(t){this.setAttribute("animal",t)}get artStyle(){let t=(this.getAttribute("art-style")||this.getAttribute("style-name")||"matte").trim().toLowerCase();return t==="plush"||t==="pixel"?"cel":t==="cel"||t==="print"||t==="planar"?t:"matte"}set artStyle(t){this.setAttribute("art-style",t)}get variant(){return this.getAttribute("variant")==="full"?"full":"bust"}set variant(t){this.setAttribute("variant",t)}get pose(){let t=this.getAttribute("pose");return t==="work"||t==="rest"||t==="auto"?t:"sit"}set pose(t){this.setAttribute("pose",t)}effectivePose(){return this.pose!=="auto"?this.pose==="work"||this.pose==="rest"?this.pose:"sit":this.sm.activeState==="working"?"work":this.sm.activeState==="focus_dnd"?"rest":"sit"}get state(){return this.sm.activeState}set state(t){this.setAttribute("state",t)}get size(){let t=Number(this.getAttribute("size")||40);return Number.isFinite(t)&&t>=16?Math.round(t):40}set size(t){this.setAttribute("size",String(t))}get ring(){let t=this.getAttribute("ring");return t===null?!0:t!=="false"&&t!=="0"}set ring(t){this.setAttribute("ring",t?"true":"false")}get shape(){return this.getAttribute("shape")==="floating"?"floating":"medallion"}set shape(t){this.setAttribute("shape",t)}get engine(){let t=(this.getAttribute("engine")||"auto").trim().toLowerCase();return t==="rig"||t==="webp-seq"||t==="static"||t==="rive"?t:"auto"}set engine(t){this.setAttribute("engine",t)}get motion(){let t=(this.getAttribute("motion")||"auto").trim().toLowerCase();return t==="reduced"||t==="off"?t:"auto"}set motion(t){this.setAttribute("motion",t)}get assetBase(){return(this.getAttribute("asset-base")||ht).replace(/\/$/,"")}set assetBase(t){this.setAttribute("asset-base",t)}triggerCelebrate(){this.applyState("celebrate")}getTelemetry(){let t=this.portrait,i=this.sm.activeState;return{engine:this.activeEngine,state:i,fps:Math.round(this.fpsAvg),frameTimeMs:Number(this.frameTimeAvg.toFixed(2)),cutoutBytes:t?this.shape==="floating"?t.cutouts.floating_bytes:t.cutouts.medallion_bytes:0,seqStateBytes:t?.sequences[i]?.bytes??0,seqTotalBytes:t?.sequences_total_bytes??0,calibrated:!!t?.rig.calibrated}}connectedCallback(){ct(),this.syncLayoutAttrs(),this.applyState(H(this.getAttribute("state"))),typeof window<"u"&&"matchMedia"in window&&(this.reducedMql=window.matchMedia("(prefers-reduced-motion: reduce)"),this.reducedMql.addEventListener("change",this.onMotionPrefChange)),this.stopObserving=I.observeHost(this,t=>{this.visible=t,t?this.ensureLoop():this.stopLoop()}),document.addEventListener("visibilitychange",this.onVisibilityChange),this.hydrate()}disconnectedCallback(){this.stopLoop(),window.clearTimeout(this.manifestRetryTimer),window.clearTimeout(this.celebrateTimer),this.stopObserving?.(),this.visible=!1,this.reducedMql?.removeEventListener("change",this.onMotionPrefChange),document.removeEventListener("visibilitychange",this.onVisibilityChange),this.riveAdapter?.destroy(),this.riveAdapter=null}attributeChangedCallback(t,i,s){if(!(i===s||!this.isConnected)){if(t==="state"){this.applyState(H(s));return}if(t==="size"||t==="ring"||t==="motion"){this.syncLayoutAttrs(),this.activeEngine==="rig"&&(this.isMotionDisabled()?(this.stopLoop(),this.renderStaticRigPose()):this.ensureLoop());return}(t==="animal"||t==="art-style"||t==="style-name"||t==="variant"||t==="pose"||t==="shape"||t==="engine"||t==="asset-base"||t==="rive-src")&&(this.syncLayoutAttrs(),this.hydrate())}}onMotionPrefChange=()=>{this.syncLayoutAttrs(),this.isMotionDisabled()?(this.stopLoop(),this.renderStaticRigPose()):this.ensureLoop()};onVisibilityChange=()=>{document.visibilityState==="hidden"?this.stopLoop():this.visible&&this.ensureLoop()};isMotionDisabled(){return this.motion==="off"||this.motion==="reduced"?!0:!!this.reducedMql?.matches}syncLayoutAttrs(){let t=this.size;this.style.setProperty("--dh-size",`${t}px`),this.stageEl.dataset.ring=String(this.ring),this.stageEl.dataset.shape=this.shape,this.stageEl.dataset.variant=this.portrait?.variant??this.variant,this.stageEl.dataset.compact=String(t<32),this.stageEl.dataset.motion=this.isMotionDisabled()?this.motion==="off"?"off":"reduced":"on"}applyState(t){let i=this.sm.setState(t,performance.now());this.stageEl.dataset.state=this.sm.activeState,i&&this.dispatchEvent(new CustomEvent("dh-state-change",{bubbles:!0,composed:!0,detail:i})),this.riveAdapter?.applyState(this.sm.activeState),this.variant==="full"&&this.pose==="auto"&&i&&this.hydrate(),window.clearTimeout(this.celebrateTimer),this.sm.activeState==="celebrate"&&(this.activeEngine!=="rig"||this.isMotionDisabled())&&(this.celebrateTimer=window.setTimeout(()=>{this.sm.activeState==="celebrate"&&(this.sm.setState(this.sm.baseState,performance.now()),this.stageEl.dataset.state=this.sm.activeState,this.dispatchEvent(new CustomEvent("dh-celebrate-end",{bubbles:!0,composed:!0,detail:{animal:this.animal,artStyle:this.artStyle,restored:this.sm.activeState}})),this.variant==="full"&&this.pose==="auto"?this.hydrate():this.activeEngine==="webp-seq"&&this.applyWebpSeqSrc(),this.activeEngine==="rig"&&this.renderStaticRigPose())},1500)),this.activeEngine==="webp-seq"?this.applyWebpSeqSrc():this.activeEngine==="rig"&&this.isMotionDisabled()&&this.renderStaticRigPose()}cutoutUrl(t){let i=this.shape==="floating"?t.cutouts.floating:t.cutouts.medallion;return`${this.assetBase}/${i}`}imgRetryTimer=0;imgTargetUrl="";setImgSrcWithRetry(t){window.clearTimeout(this.imgRetryTimer),this.imgTargetUrl=t;let i=0;this.imgEl.onerror=()=>{if(!(this.imgTargetUrl!==t||!this.isConnected)&&i<U.length){let s=U[i++];this.imgRetryTimer=window.setTimeout(()=>{this.imgTargetUrl===t&&this.isConnected&&(this.imgEl.src=et(t,i))},s)}},this.imgEl.src=t}applyWebpSeqSrc(){if(!this.portrait)return;let t=this.portrait.sequences[this.sm.activeState];if(t&&!this.isMotionDisabled()){let i=this.sm.activeState==="celebrate"?`?t=${Date.now()}`:"";this.setImgSrcWithRetry(`${this.assetBase}/${t.path}${i}`)}else this.setImgSrcWithRetry(this.cutoutUrl(this.portrait))}async hydrate(){let t=++this.loadSeq,i=this.assetBase;try{this.manifest=await dt(i)}catch{if(t!==this.loadSeq||!this.isConnected)return;this.dispatchFallback("manifest-unavailable");this.stopLoop();this.activeEngine="static";this.stageEl.dataset.engine="static";this.canvasEl.hidden=!0;this.imgEl.hidden=!1;let f=this.variant==="full"?`full_${this.effectivePose()}_${this.artStyle}_${this.animal}`:`bust_${this.artStyle}_${this.animal}`;this.setImgSrcWithRetry(`${i}/cutouts/${this.shape}/${f}.webp`);window.clearTimeout(this.manifestRetryTimer);this.manifestRetryTimer=window.setTimeout(()=>{this.isConnected&&this.hydrate()},3000);return}if(t!==this.loadSeq||!this.isConnected)return;let s=this.variant==="full"?`${this.artStyle}_full_${this.effectivePose()}_${this.animal}`:`${this.artStyle}_${this.animal}`,e=this.manifest.portraits[s]??this.manifest.portraits[`${this.artStyle}_${this.animal}`]??this.manifest.portraits[`${this.animal}:${this.artStyle}`]??this.manifest.portraits[`matte_${this.animal}`]??this.manifest.portraits.matte_aby??this.manifest.portraits["aby:matte"];if(!e)return;this.portrait=e,this.stageEl.dataset.variant=e.variant??"bust";let r=this.manifest.animals.find(E=>E.id===e.animal),n=r?`${r.name.zh} ${r.name.en}`:e.animal;this.stageEl.setAttribute("role","img"),this.stageEl.setAttribute("aria-label",n),this.imgEl.alt="";let l=this.engine,f=this.getAttribute("rive-src"),p;if(l==="rive"||l==="auto"&&f?p="rive":l==="webp-seq"?p=Object.keys(e.sequences).length>0?"webp-seq":"static":l==="static"?p="static":l==="rig"?p="rig":p=this.size>=22?"rig":"static",p==="rive"&&f){this.activateRive(f,e);return}if(p==="webp-seq"){this.stopLoop(),this.activeEngine="webp-seq",this.stageEl.dataset.engine="webp-seq",this.canvasEl.hidden=!0,this.imgEl.hidden=!1,this.applyWebpSeqSrc(),this.dispatchReady();return}if(p==="rig"){let E=this.cutoutUrl(e);try{let m=await tt(E);if(t!==this.loadSeq||!this.isConnected)return;this.loadedImg=m,this.loadedImgUrl=E,this.activeEngine="rig",this.stageEl.dataset.engine="rig",this.imgEl.hidden=!0,this.imgEl.removeAttribute("src"),this.canvasEl.hidden=!1,this.renderStaticRigPose(),this.isMotionDisabled()?this.stopLoop():this.ensureLoop(),this.dispatchReady();return}catch{if(t!==this.loadSeq||!this.isConnected)return;this.dispatchFallback("cutout-load-failed"),this.activateStatic(e);return}}this.activateStatic(e)}activateRive(t,i){this.stopLoop(),this.imgEl.hidden=!0,this.imgEl.removeAttribute("src"),this.canvasEl.hidden=!1,this.riveAdapter||(this.riveAdapter=new Y),this.riveAdapter.mount(this.canvasEl,t,"CompanionSM",()=>{this.activeEngine="rive",this.stageEl.dataset.engine="rive",this.riveAdapter?.applyState(this.sm.activeState),this.dispatchReady()},()=>{this.dispatchFallback("rive-runtime-unavailable"),this.activateStatic(i)})||(this.dispatchFallback("rive-runtime-unavailable"),this.activateStatic(i))}activateStatic(t){this.stopLoop(),this.activeEngine="static",this.stageEl.dataset.engine="static",this.canvasEl.hidden=!0,this.imgEl.hidden=!1;let i=this.cutoutUrl(t);this.setImgSrcWithRetry(i),tt(i).catch(()=>{}),this.dispatchReady()}renderStaticRigPose(){!this.portrait||!this.loadedImg||I.getInstance().renderToCanvas(this.canvasEl,this.loadedImgUrl,this.loadedImg,this.portrait.rig,this.portrait.style,this.shape,this.sm.sampleStaticPose(),this.size,this.portrait.variant??"bust")}updateProximityPointer(){if(!z.active||this.size<34){this.sm.setPointer(0,0,0);return}let t=this.getBoundingClientRect();if(!t.width||!t.height)return;let i=t.left+t.width*.5,s=t.top+t.height*.5,e=z.x-i,r=z.y-s,n=Math.hypot(e,r),l=380;if(n>=l){this.sm.setPointer(0,0,0);return}let f=Math.pow(Math.max(0,1-n/l),1.4),p=Math.max(t.width*.8,120);this.sm.setPointer(e/p,r/p,f)}ensureLoop(){this.rafId||this.activeEngine!=="rig"||!this.visible||document.hidden||this.isMotionDisabled()||(this.lastTs=performance.now(),this.rafId=requestAnimationFrame(this.tick))}stopLoop(){this.rafId&&(cancelAnimationFrame(this.rafId),this.rafId=0)}tick=t=>{if(this.rafId=0,!this.isConnected||!this.visible||this.activeEngine!=="rig"||!this.portrait||!this.loadedImg)return;let i=Math.max(1,t-this.lastTs);this.lastTs=t,this.updateProximityPointer();let s=performance.now(),e=this.sm.step(t,i*.001);I.getInstance().renderToCanvas(this.canvasEl,this.loadedImgUrl,this.loadedImg,this.portrait.rig,this.portrait.style,this.shape,e,this.size,this.portrait.variant??"bust");let r=performance.now()-s,n=Math.min(120,1e3/i);this.fpsAvg=this.fpsAvg?this.fpsAvg*.9+n*.1:n,this.frameTimeAvg=this.frameTimeAvg?this.frameTimeAvg*.9+r*.1:r,this.rafId=requestAnimationFrame(this.tick)};dispatchReady(){this.dispatchEvent(new CustomEvent("dh-ready",{bubbles:!0,composed:!0,detail:{animal:this.animal,artStyle:this.artStyle,engine:this.activeEngine}}))}dispatchFallback(t){this.dispatchEvent(new CustomEvent("dh-fallback",{bubbles:!0,composed:!0,detail:{reason:t,animal:this.animal,artStyle:this.artStyle}}))}};function pt(o="dh-companion"){typeof customElements<"u"&&!customElements.get(o)&&customElements.define(o,q)}pt();export{q as DhCompanionElement,pt as registerCompanionElement};
//# sourceMappingURL=dh-companion.esm.js.map
