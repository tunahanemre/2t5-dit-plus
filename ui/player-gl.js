'use strict';
/* GPU view tools for the player (WebGL2): a .cube 3D LUT, false color, zebra and focus peaking, all in ONE fragment shader on whatever is shown (a video frame, a proxy frame or a /frame still).
   FALSE COLOR copies Blackmagic's in-camera scheme (Pocket Cinema Camera manual, March 2025, "False Color": chart 95%WC / 80%WC / MG+1 / 18%MG / NBDL / BDL; colors sampled from the chart in the manual,
   thresholds read off it and expressed in STOPS around 18% grey) and ALWAYS measures the ORIGINAL signal (never the LUT'd image): the code value is turned into scene exposure with the clip's own camera log
   curve (stops relative to 18% grey), so a color means the same exposure on every camera. Rec.709 clips are measured as IRE on the 709 signal; an unknown curve is measured as IRE on the raw signal.
   Zebra and peaking work on the picture as shown (after the LUT when it is on).
   Exposes DITGL = { parseCube, create, curveOf, stopsOf, BANDS, CURVES }. create(canvas) returns null when WebGL2 is missing. */
const DITGL = (() => {
  /* .cube text -> {size, dmin, dmax, data: Float32Array RGBA} (R varies fastest, as in the file). 1D LUTs are not supported (returns null). */
  function parseCube(text) {
    let n = 0, dmin = [0, 0, 0], dmax = [1, 1, 1]; const v = [];
    for (const raw of String(text).split(/\r?\n/)) {
      const l = raw.replace(/#.*/, '').trim(); if (!l) continue;
      const p = l.split(/\s+/);
      if (p[0] === 'LUT_3D_SIZE') n = +p[1];
      else if (p[0] === 'DOMAIN_MIN') dmin = p.slice(1, 4).map(Number);
      else if (p[0] === 'DOMAIN_MAX') dmax = p.slice(1, 4).map(Number);
      else if (p[0] === 'LUT_1D_SIZE') return null;
      else if (/^[-+\d.]/.test(p[0]) && p.length >= 3) v.push(+p[0], +p[1], +p[2]);
    }
    if (!n || v.length !== n * n * n * 3) return null;
    const data = new Float32Array(n * n * n * 4);
    for (let i = 0, j = 0; i < v.length; i += 3, j += 4) { data[j] = v[i]; data[j + 1] = v[i + 1]; data[j + 2] = v[i + 2]; data[j + 3] = 1; }
    return { size: n, dmin, dmax, data };
  }

  /* camera log curves: code value (0..1) -> scene linear (18% grey = 0.18). Index = the shader's uCurve. */
  const CURVES = [
    { id: 'rec709', name: 'Rec.709', dec: (v) => (v < .081 ? v / 4.5 : Math.pow((v + .099) / 1.099, 1 / .45)) },
    { id: 'logc3', name: 'LogC3', dec: (t) => (t < 0.1496582 ? (t - .092809) / 5.367655 : (Math.pow(10, (t - .385537) / .24719) - .052272) / 5.555556) },
    { id: 'logc4', name: 'LogC4', dec: (t) => { const a = (Math.pow(2, 18) - 16) / 117.45, b = (1023 - 95) / 1023, c = 95 / 1023, s = (7 * Math.LN2 * Math.pow(2, 7 - 14 * c / b)) / (a * b), tt = (Math.pow(2, 14 * (-c / b) + 6) - 64) / a; return t < 0 ? t * s + tt : (Math.pow(2, 14 * (t - c) / b + 6) - 64) / a; } },
    { id: 'bmdfilm5', name: 'BMD Film Gen 5', dec: (y) => (y < .09246575342465753 ? (y - .09246575342465753) / 8.283611967813198 : Math.exp((y - .5300133039991739) / .08692876065491224) - .005494072432257808) },
    { id: 'log3g10', name: 'Log3G10', dec: (y) => (y < 0 ? y / 15.1927 - .01 : (Math.pow(10, y / .224282) - 1) / 155.975327 - .01) },
    { id: 'slog3', name: 'S-Log3', dec: (y) => (y >= 171.2102946929 / 1023 ? Math.pow(10, (y * 1023 - 420) / 261.5) * .19 - .01 : (y * 1023 - 95) * .01125 / (171.2102946929 - 95)) },
    { id: 'applelog', name: 'Apple Log', dec: (c) => (c >= 47.28711236 * Math.pow(.01 + .05641088, 2) ? Math.pow(2, (c - .69336945) / .08550479) - .00964052 : Math.sqrt(c / 47.28711236) - .05641088) },
    { id: 'vlog', name: 'V-Log', dec: (y) => (y >= .181 ? Math.pow(10, (y - .598206) / .241514) - .00873 : (y - .125) / 5.6) },
    { id: 'gopro', name: 'GoPro Flat', dec: (y) => (Math.pow(113, y) - 1) / 112 },
  ];
  const stopsOf = (curve, code) => Math.log2(Math.max(CURVES[curve].dec(code), 1e-6) / .18);
  const CLIP = CURVES.map((c, i) => stopsOf(i, 1) * (i === 0 ? 1 : 1));   /* the stops at the curve's own maximum code value (Rec.709: +2.47, a 100% white) */
  /* the clip's camera_log text -> {curve index, label, note}. No log (empty / 709) = Rec.709 IRE; text we do not know = IRE on the raw signal. */
  function curveOf(txt) {
    const t = String(txt == null ? '' : txt).trim();
    if (!t || /^(none|off|sdr)$|709/i.test(t)) return { i: 0, label: 'Rec.709', note: 'IRE on the 709 signal' };
    if (/log\s*-?c\s*-?4/i.test(t)) return { i: 2, label: 'LogC4', note: 'stops from the log signal' };
    if (/log\s*-?c/i.test(t)) return { i: 1, label: 'LogC3', note: 'stops from the log signal' };
    if (/film.*5|bmd.*film|bmdfilm/i.test(t)) return { i: 3, label: 'BMD Film Gen 5', note: 'stops from the log signal' };
    if (/log3g10|redlog|red.*log/i.test(t)) return { i: 4, label: 'Log3G10', note: 'stops from the log signal' };
    if (/s-?log\s*-?3/i.test(t)) return { i: 5, label: 'S-Log3', note: 'stops from the log signal' };
    if (/apple/i.test(t)) return { i: 6, label: 'Apple Log', note: 'stops from the log signal' };
    if (/v-?log/i.test(t)) return { i: 7, label: 'V-Log', note: 'stops from the log signal' };
    if (/^(gopro\s*)?flat\b|gopro\s*flat/i.test(t)) return { i: 8, label: 'GoPro Flat', note: 'stops from the log signal' };      /* "GoPro GP-Log" is a different profile: it is NOT read with the Flat curve */
    return { i: 0, label: 'curve unknown', note: 'IRE on raw signal', unknown: true };
  }
  /* The curve to measure a clip with, from its /play doc. A RAW clip (RED, BRAW, ARRIRAW) is shown through the maker's own Rec.709 conversion (view_lut_baked), so the picture is NOT log: its
     camera_log names the camera's log, but the pixels are Rec.709, and reading them with the log curve puts every band 0.2 to 2 stops off. Those are measured as IRE on the Rec.709 decode. */
  function curveFor(info) {
    const i = info || {};
    if (i.view_lut_baked) return { i: 0, label: 'Rec.709 decode of RAW', note: 'IRE on the Rec.709 decode of the RAW', raw709: true };
    return curveOf(i.camera_log);
  }
  /* Blackmagic false color, in stops around 18% grey (the same table is in the shader): colors sampled from the chart in the manual */
  const BANDS = (clip) => [
    { id: 'wc95', name: '95%WC', note: 'White clipping', from: clip - .15, col: [226, 12, 2] },
    { id: 'wc80', name: '80%WC', note: 'Near white clipping', from: clip - .45, col: [252, 247, 24] },
    { id: 'mg1', name: 'MG+1', note: 'One stop over middle gray', from: .5, to: 1.25, col: [241, 179, 188] },
    { id: 'mg', name: '18%MG', note: 'Middle gray', from: -.4, to: .4, col: [86, 200, 60] },
    { id: 'nbdl', name: 'NBDL', note: 'Near black detail loss', from: -3, to: -2, col: [30, 0, 219] },
    { id: 'bdl', name: 'BDL', note: 'Black detail loss', to: -3, col: [119, 22, 119] },
  ];

  const VS = `#version 300 es
in vec2 p; out vec2 vUv; void main(){ vUv = p * .5 + .5; gl_Position = vec4(p, 0., 1.); }`;
  const FS = `#version 300 es
precision highp float; precision highp sampler3D;
uniform sampler2D uSrc; uniform sampler3D uLut;
uniform vec2 uRes; uniform float uTime;
uniform int uLutOn; uniform float uLutN; uniform vec3 uDmin; uniform vec3 uDmax; uniform int uSplit; uniform float uSplitX;
uniform int uMode; uniform float uZ1; uniform int uZ2; uniform vec2 uSkin;
uniform int uCurve; uniform float uClip;
uniform int uPeak; uniform vec3 uPeakCol; uniform float uPeakT;
uniform float uFcA; uniform float uZbA; uniform float uPkA;
in vec2 vUv; out vec4 o;
bool lutHere(){ return uLutOn == 1 && !(uSplit == 1 && vUv.x < uSplitX); }
vec3 look(vec2 uv){
  vec3 c = texture(uSrc, uv).rgb;
  if (lutHere()) { vec3 t = clamp((c - uDmin) / (uDmax - uDmin), 0., 1.); t = t * (uLutN - 1.) / uLutN + .5 / uLutN; c = texture(uLut, t).rgb; }
  return c;
}
float Y(vec3 c){ return dot(c, vec3(.2126, .7152, .0722)); }
vec3 dec(vec3 y){
  vec3 r;
  for (int k = 0; k < 3; k++) {
    float v = y[k], x;
    if (uCurve == 0) x = v < .081 ? v / 4.5 : pow((v + .099) / 1.099, 1. / .45);
    else if (uCurve == 1) x = v < .1496582 ? (v - .092809) / 5.367655 : (pow(10., (v - .385537) / .24719) - .052272) / 5.555556;
    else if (uCurve == 2) { float a = 2231.8263, b = .907136, c = .092864, s = 0.0004; float tt = (exp2(14. * (-c / b) + 6.) - 64.) / a; s = (7. * .693147 * exp2(7. - 14. * c / b)) / (a * b); x = v < 0. ? v * s + tt : (exp2(14. * (v - c) / b + 6.) - 64.) / a; }
    else if (uCurve == 3) x = v < .09246575 ? (v - .09246575) / 8.283612 : exp((v - .5300133) / .08692876) - .005494072;
    else if (uCurve == 4) x = v < 0. ? v / 15.1927 - .01 : (pow(10., v / .224282) - 1.) / 155.975327 - .01;
    else if (uCurve == 5) x = v >= .1673609 ? pow(10., (v * 1023. - 420.) / 261.5) * .19 - .01 : (v * 1023. - 95.) * .01125 / 76.2102947;
    else if (uCurve == 6) x = v >= .2085976 ? exp2((v - .69336945) / .08550479) - .00964052 : sqrt(max(v, 0.) / 47.28711236) - .05641088;
    else if (uCurve == 7) x = v >= .181 ? pow(10., (v - .598206) / .241514) - .00873 : (v - .125) / 5.6;
    else x = (pow(113., v) - 1.) / 112.;
    r[k] = x;
  }
  return r;
}
void main(){
  vec3 c = look(vUv);
  vec3 col = c;
  if (uMode == 1) {
    vec3 raw = texture(uSrc, vUv).rgb;                                   /* ALWAYS the original signal, never the LUT'd picture */
    float st = log2(max(dot(dec(raw), vec3(.2126, .7152, .0722)), 1e-6) / .18);
    vec3 fc = vec3(Y(c));                                                /* the rest of the picture stays greyscale */
    if (st >= uClip - .15) fc = vec3(226., 12., 2.) / 255.;
    else if (st >= uClip - .45) fc = vec3(252., 247., 24.) / 255.;
    else if (st >= .5 && st < 1.25) fc = vec3(241., 179., 188.) / 255.;
    else if (st >= -.4 && st < .4) fc = vec3(86., 200., 60.) / 255.;
    else if (st >= -3. && st < -2.) fc = vec3(30., 0., 219.) / 255.;
    else if (st < -3.) fc = vec3(119., 22., 119.) / 255.;
    col = mix(c, fc, uFcA);
  } else if (uMode == 2) {
    float ire = Y(c) * 100.;
    float a = mod(gl_FragCoord.x + gl_FragCoord.y - uTime * 28., 16.);
    float b = mod(gl_FragCoord.x - gl_FragCoord.y + uTime * 28., 16.);
    if (ire >= uZ1 * 100.) col = mix(c, a < 8. ? vec3(1.) : c * .35, uZbA);
    else if (uZ2 == 1 && ire >= uSkin.x && ire < uSkin.y) col = mix(c, b < 8. ? vec3(1., .46, .72) : c * .55, uZbA);
  }
  if (uPeak == 1) {
    vec2 d = 1. / uRes;
    float e = abs(Y(look(vUv + vec2(d.x, 0.))) - Y(look(vUv - vec2(d.x, 0.)))) + abs(Y(look(vUv + vec2(0., d.y))) - Y(look(vUv - vec2(0., d.y))));
    if (e > uPeakT) col = mix(col, uPeakCol, uPkA);
  }
  o = vec4(col, 1.);
}`;

  function create(canvas) {
    const gl = canvas.getContext('webgl2', { preserveDrawingBuffer: true, premultipliedAlpha: false, antialias: false });
    if (!gl) return null;
    const sh = (t, s) => { const x = gl.createShader(t); gl.shaderSource(x, s); gl.compileShader(x); if (!gl.getShaderParameter(x, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(x)); return x; };
    const pr = gl.createProgram(); gl.attachShader(pr, sh(gl.VERTEX_SHADER, VS)); gl.attachShader(pr, sh(gl.FRAGMENT_SHADER, FS)); gl.linkProgram(pr);
    if (!gl.getProgramParameter(pr, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(pr));
    gl.useProgram(pr);
    const buf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buf); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(pr, 'p'); gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    const U = (n) => gl.getUniformLocation(pr, n);
    const tex = gl.createTexture(); gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);
    const lutTex = gl.createTexture(); let lut = null;
    gl.uniform1i(U('uSrc'), 0); gl.uniform1i(U('uLut'), 1);
    return {
      setLut(l) {
        lut = l; if (!l) return;
        gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_3D, lutTex);
        gl.texParameteri(gl.TEXTURE_3D, gl.TEXTURE_MIN_FILTER, gl.LINEAR); gl.texParameteri(gl.TEXTURE_3D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_3D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_3D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_3D, gl.TEXTURE_WRAP_R, gl.CLAMP_TO_EDGE);
        gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);                 /* a 3D texture refuses the flip (INVALID_OPERATION); the picture texture wants it */
        gl.texImage3D(gl.TEXTURE_3D, 0, gl.RGBA16F, l.size, l.size, l.size, 0, gl.RGBA, gl.FLOAT, l.data);
        gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);
        gl.activeTexture(gl.TEXTURE0);
      },
      hasLut: () => !!lut,
      /* src: <video>, <img> or <canvas>; o: {lut, split, mode:'none'|'false'|'zebra', curve, z1, skin2, peak, pcol:[r,g,b], pt, t, fcA, zbA, pkA} */
      draw(src, o) {
        const w = canvas.width, h = canvas.height; if (!w || !h) return false;
        gl.viewport(0, 0, w, h); gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, tex);
        try { gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, src); } catch (e) { return false; }
        const on = !!(o.lut && lut), cv = o.curve | 0;
        gl.uniform2f(U('uRes'), w, h); gl.uniform1f(U('uTime'), o.t || 0);
        gl.uniform1i(U('uLutOn'), on ? 1 : 0); gl.uniform1i(U('uSplit'), o.split ? 1 : 0); gl.uniform1f(U('uSplitX'), o.splitX == null ? .5 : o.splitX);
        if (on) { gl.uniform1f(U('uLutN'), lut.size); gl.uniform3fv(U('uDmin'), lut.dmin); gl.uniform3fv(U('uDmax'), lut.dmax); gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_3D, lutTex); }
        gl.uniform1i(U('uMode'), o.mode === 'false' ? 1 : o.mode === 'zebra' ? 2 : 0); gl.uniform1f(U('uZ1'), o.z1 == null ? .95 : o.z1);
        gl.uniform1i(U('uCurve'), cv); gl.uniform1f(U('uClip'), CLIP[cv]);
        gl.uniform1i(U('uZ2'), o.skin2 ? 1 : 0); gl.uniform2f(U('uSkin'), 52, 56);
        gl.uniform1f(U('uFcA'), o.fcA == null ? 1 : o.fcA); gl.uniform1f(U('uZbA'), o.zbA == null ? 1 : o.zbA); gl.uniform1f(U('uPkA'), o.pkA == null ? 1 : o.pkA);
        gl.uniform1i(U('uPeak'), o.peak ? 1 : 0); gl.uniform3fv(U('uPeakCol'), o.pcol || [1, 0, 0]); gl.uniform1f(U('uPeakT'), o.pt == null ? .18 : o.pt);
        gl.drawArrays(gl.TRIANGLES, 0, 3); return true;
      },
    };
  }
  return { parseCube, create, curveOf, curveFor, stopsOf, BANDS, CURVES, CLIP };
})();
