// Thin engine over the official Live2D Cubism 5 Web Framework (CubismWebFramework 5-r.1).
// renderer.js owns all behaviour (inputs, mappings, expressions, lip sync...); this file only
// loads a model, runs motions / physics / pose in the right order, and draws it with WebGL.
//
// Frame order (same as Live2D's official sample):
//   loadParameters -> hooks.beforeMotion -> motions -> hooks.afterMotion -> saveParameters
//   -> physics -> pose -> model.update -> draw
import { CubismFramework } from '../framework/src/live2dcubismframework';
import { CubismUserModel } from '../framework/src/model/cubismusermodel';
import { CubismMatrix44 } from '../framework/src/math/cubismmatrix44';
import { csmVector } from '../framework/src/type/csmvector';

const PRIORITY_IDLE = 1;
const PRIORITY_FORCE = 3;
const MASK_BUFFERS = 4;   // render textures for clipping masks
const MASK_SIZE = 2048;   // px per mask texture

let frameworkStarted = false;
function startFramework(): void {
  if (frameworkStarted) return;
  // Warnings and errors from the framework also go to bridge.log (through boot.js).
  const logFunction = (m: string) => {
    console.log('[Cubism] ' + m);
    const boot = (window as any).__bridgeBoot;
    if (boot) boot('cubism: ' + String(m).trim());
  };
  CubismFramework.startUp({ logFunction, loggingLevel: 3 } as any);
  CubismFramework.initialize();
  frameworkStarted = true;
}

class BridgeModel extends CubismUserModel {
  motionsByGroup: Record<string, any[]> = {};
  get core(): any { return (this as any)._model; }
  get motionManager(): any { return (this as any)._motionManager; }
  get physics(): any { return (this as any)._physics; }
  get pose(): any { return (this as any)._pose; }
}

type Hooks = {
  onFrame?: (dt: number) => void;
  beforeMotion?: () => void;
  afterMotion?: () => void;
  onMotionFinished?: (group: string, index: number) => void;
  onError?: (where: string, e: any) => void;
};

type LoadOptions = {
  base: string;                       // URL prefix of the model folder, ends with '/'
  settings: any;                      // parsed .model3.json
  motions: Record<string, string[]>;  // group -> motion files (relative to base)
};

const enc = (p: string) => p.split('/').map(encodeURIComponent).join('/');

class Engine {
  canvas: HTMLCanvasElement;
  gl: WebGLRenderingContext | WebGL2RenderingContext;
  hooks: Hooks;
  model: BridgeModel | null = null;
  textures: WebGLTexture[] = [];
  mvp = new CubismMatrix44();
  place = { cx: 0, cy: 0, scale: 1, rotation: 0 }; // CSS px, CSS px per canvas px, radians
  color: [number, number, number, number] = [1, 1, 1, 1];
  physicsOn = true;
  idleGroup: string | null = null;
  current: { group: string; index: number } | null = null;
  canvasInfo: any = null;
  dpr = 1;
  fps = 0;
  private last = 0;
  private fpsFrames = 0;
  private fpsStart = 0;
  private loadToken = 0;
  private errorShown = false;

  constructor(canvas: HTMLCanvasElement, hooks: Hooks) {
    this.canvas = canvas;
    this.hooks = hooks || {};
    const opts = { alpha: true, premultipliedAlpha: true, antialias: true, preserveDrawingBuffer: false };
    const gl = (canvas.getContext('webgl2', opts) || canvas.getContext('webgl', opts)) as any;
    if (!gl) throw new Error('WebGL is not available');
    this.gl = gl;
    requestAnimationFrame(this.tick);
  }

  // ------------------------------------------------------------ loading

  async load(o: LoadOptions): Promise<any> {
    this.unload();
    const token = ++this.loadToken;
    const refs = (o.settings && o.settings.FileReferences) || {};
    const get = async (file: string): Promise<ArrayBuffer> => {
      const r = await fetch(o.base + enc(file));
      if (!r.ok) throw new Error(file + ': HTTP ' + r.status);
      return r.arrayBuffer();
    };

    const m = new BridgeModel();
    m.loadModel(await get(refs.Moc));
    if (!m.getModel()) throw new Error('the .moc3 could not be loaded (is the Cubism Core recent enough for this model?)');

    if (refs.Physics) {
      try { const b = await get(refs.Physics); m.loadPhysics(b, b.byteLength); } catch (e) { this.report('physics', e); }
    }
    if (refs.Pose) {
      try { const b = await get(refs.Pose); m.loadPose(b, b.byteLength); } catch (e) { this.report('pose', e); }
    }
    for (const group of Object.keys(o.motions || {})) {
      m.motionsByGroup[group] = [];
      for (const file of o.motions[group]) {
        try {
          const b = await get(file);
          const motion: any = m.loadMotion(b, b.byteLength, group + ':' + file);
          // Motions expect eye-blink / lip-sync id lists (null = crash in updateParameters).
          // renderer.js does blinking and lip sync itself, so give them empty lists.
          if (motion && typeof motion.setEffectIds === 'function') motion.setEffectIds(new csmVector(), new csmVector());
          m.motionsByGroup[group].push(motion);
        } catch (e) {
          this.report('motion ' + file, e);
          m.motionsByGroup[group].push(null);
        }
      }
    }

    // One mask buffer holds a limited number of clipping masks (about 36). Detailed models
    // such as 2wintails have more, and the extra clipped parts (shading, mouth inside, eye
    // details) then draw unclipped: red patches, doubled eyelids, odd mouth. Use several buffers.
    (m as any).createRenderer(MASK_BUFFERS);
    const r: any = m.getRenderer();
    try { if (r.setClippingMaskBufferSize) r.setClippingMaskBufferSize(MASK_SIZE); } catch (e) { /* keep default */ }
    r.startUp(this.gl);
    r.setIsPremultipliedAlpha(true);
    const texFiles: string[] = refs.Textures || [];
    for (let i = 0; i < texFiles.length; i++) {
      const t = await this.loadTexture(o.base + enc(texFiles[i]));
      this.textures.push(t);
      r.bindTexture(i, t);
    }

    if (token !== this.loadToken) { this.disposeModel(m); throw new Error('superseded by another load'); }

    const ph = m.physics;
    if (ph && typeof ph.stabilization === 'function') {
      try { ph.stabilization(m.getModel()); } catch (e) { /* older framework */ }
    }
    const raw = m.getModel().getModel();
    this.canvasInfo = raw.canvasinfo;
    this.model = m;
    this.current = null;
    return raw;
  }

  private loadTexture(url: string): Promise<WebGLTexture> {
    const gl = this.gl;
    return new Promise((resolve, reject) => {
      const img = new Image();
      img.onload = () => {
        const t = gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, t);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
        gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, 1);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, img);
        gl.generateMipmap(gl.TEXTURE_2D);
        gl.bindTexture(gl.TEXTURE_2D, null);
        resolve(t as WebGLTexture);
      };
      img.onerror = () => reject(new Error('texture failed: ' + url));
      img.src = url;
    });
  }

  private disposeModel(m: BridgeModel): void {
    try { m.release(); } catch (e) { /* ignore */ }
    for (const t of this.textures) this.gl.deleteTexture(t);
    this.textures = [];
  }

  unload(): void {
    if (!this.model) return;
    const m = this.model;
    this.model = null;
    this.current = null;
    this.disposeModel(m);
  }

  // ------------------------------------------------------------ motions / physics / colour

  startMotion(group: string, index: number, priority: number): boolean {
    const m = this.model;
    if (!m) return false;
    const motion = (m.motionsByGroup[group] || [])[index];
    if (!motion) return false;
    const mm = m.motionManager;
    if (priority >= PRIORITY_FORCE) mm.setReservePriority(priority);
    else if (!mm.reserveMotion(priority)) return false;
    mm.startMotionPriority(motion, false, priority);
    this.current = group === this.idleGroup && priority === PRIORITY_IDLE ? null : { group, index };
    return true;
  }

  stopMotions(): void {
    if (!this.model) return;
    this.model.motionManager.stopAllMotions();
    this.current = null;
  }

  setPhysics(enabled: boolean): void { this.physicsOn = enabled; }

  setWind(x: number): void {
    const ph = this.model && this.model.physics;
    if (!ph) return;
    const opt = typeof ph.getOption === 'function' ? ph.getOption() : ph._options;
    if (!opt || !opt.wind) return;
    opt.wind.x = x;
    if (typeof ph.setOptions === 'function') ph.setOptions(opt);
  }

  setColor(rgba: number[] | null): void {
    this.color = rgba ? [rgba[0], rgba[1], rgba[2], rgba[3]] : [1, 1, 1, 1];
  }

  // Multiply colour on single art meshes (Cubism 4.2+ feature). rgba null = remove.
  tintMeshes(spec: { exact?: string[]; contains?: string[]; indices?: number[]; rgba: number[] | null }): number {
    const m = this.model;
    if (!m) return 0;
    const model: any = m.getModel();
    if (typeof model.setMultiplyColorByRGBA !== 'function') throw new Error('this framework has no per-mesh colours');
    const ids: string[] = Array.from(model.getModel().drawables.ids);
    const exact = new Set(spec.exact || []);
    const contains = (spec.contains || []).map((s) => s.toLowerCase()).filter(Boolean);
    const picked = new Set<number>(spec.indices || []);
    ids.forEach((id, i) => {
      if (exact.has(id) || contains.some((c) => id.toLowerCase().indexOf(c) >= 0)) picked.add(i);
    });
    for (const i of picked) {
      if (i < 0 || i >= ids.length) continue;
      model.setOverwriteFlagForDrawableMultiplyColors(i, !!spec.rgba);
      if (spec.rgba) model.setMultiplyColorByRGBA(i, spec.rgba[0], spec.rgba[1], spec.rgba[2], spec.rgba[3]);
    }
    return picked.size;
  }

  // ------------------------------------------------------------ placement / geometry

  setPlacement(p: { cx: number; cy: number; scale: number; rotation: number }): void {
    this.place = p;
  }

  size(): { width: number; height: number } {
    return { width: this.canvas.clientWidth || window.innerWidth, height: this.canvas.clientHeight || window.innerHeight };
  }

  // CSS px on screen -> model units (Cubism vertex space, y up).
  screenToUnits(x: number, y: number): [number, number] | null {
    const ci = this.canvasInfo;
    if (!ci) return null;
    const { cx, cy, scale, rotation } = this.place;
    const c = Math.cos(rotation), s = Math.sin(rotation);
    const dx = x - cx, dy = y - cy;
    const rx = (c * dx + s * dy) / scale, ry = (-s * dx + c * dy) / scale;
    const px = rx + ci.CanvasWidth / 2, py = ry + ci.CanvasHeight / 2;
    return [(px - ci.CanvasOriginX) / ci.PixelsPerUnit, (ci.CanvasOriginY - py) / ci.PixelsPerUnit];
  }

  // Axis-aligned screen rectangle (CSS px) of the model canvas.
  bounds(): { x: number; y: number; width: number; height: number } {
    const ci = this.canvasInfo;
    if (!ci) return { x: 0, y: 0, width: 0, height: 0 };
    const { cx, cy, scale, rotation } = this.place;
    const c = Math.cos(rotation), s = Math.sin(rotation);
    const hw = ci.CanvasWidth / 2, hh = ci.CanvasHeight / 2;
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const [rx, ry] of [[-hw, -hh], [hw, -hh], [hw, hh], [-hw, hh]]) {
      const sx = cx + scale * (c * rx - s * ry), sy = cy + scale * (s * rx + c * ry);
      x0 = Math.min(x0, sx); x1 = Math.max(x1, sx); y0 = Math.min(y0, sy); y1 = Math.max(y1, sy);
    }
    return { x: x0, y: y0, width: x1 - x0, height: y1 - y0 };
  }

  // ------------------------------------------------------------ frame loop

  private report(where: string, e: any): void {
    if (this.hooks.onError) this.hooks.onError(where, e);
    else console.warn(where, e);
  }

  private resize(): void {
    this.dpr = window.devicePixelRatio || 1;
    const { width, height } = this.size();
    const w = Math.max(1, Math.round(width * this.dpr)), h = Math.max(1, Math.round(height * this.dpr));
    if (this.canvas.width !== w || this.canvas.height !== h) { this.canvas.width = w; this.canvas.height = h; }
  }

  private tick = (now: number): void => {
    requestAnimationFrame(this.tick);
    const dt = this.last ? Math.min(0.1, (now - this.last) / 1000) : 1 / 60;
    this.last = now;
    this.fpsFrames++;
    if (now - this.fpsStart >= 1000) { this.fps = (this.fpsFrames * 1000) / (now - this.fpsStart); this.fpsFrames = 0; this.fpsStart = now; }

    this.resize();
    const gl = this.gl;
    gl.viewport(0, 0, this.canvas.width, this.canvas.height);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);

    try { if (this.hooks.onFrame) this.hooks.onFrame(dt); } catch (e) { this.reportOnce('onFrame', e); }
    if (!this.model) return;
    // Draw even if the update step fails, so a bad motion never hides the model.
    try { this.update(dt); } catch (e) { this.reportOnce('update', e); }
    try { this.draw(); } catch (e) { this.reportOnce('draw', e); }
  };

  private reportOnce(where: string, e: any): void {
    if (this.errorShown) return;
    this.errorShown = true;
    this.report(where, e);
  }

  private update(dt: number): void {
    const m = this.model as BridgeModel;
    const model: any = m.getModel();
    const mm = m.motionManager;

    model.loadParameters();
    if (this.hooks.beforeMotion) this.hooks.beforeMotion();

    if (mm.isFinished()) {
      if (this.current) {
        const c = this.current;
        this.current = null;
        if (this.hooks.onMotionFinished) this.hooks.onMotionFinished(c.group, c.index);
      }
      if (!this.current && this.idleGroup && (m.motionsByGroup[this.idleGroup] || []).length) {
        this.startMotion(this.idleGroup, 0, PRIORITY_IDLE);
      }
    }
    mm.updateMotion(model, dt);

    if (this.hooks.afterMotion) this.hooks.afterMotion();
    model.saveParameters();

    if (this.physicsOn && m.physics) m.physics.evaluate(model, dt);
    if (m.pose) m.pose.updateParameters(model, dt);
    model.update();
  }

  private draw(): void {
    const m = this.model as BridgeModel;
    const r: any = m.getRenderer();
    const ci = this.canvasInfo;
    const gl = this.gl;
    const vw = this.canvas.width, vh = this.canvas.height;
    const { cx, cy, scale, rotation } = this.place;
    const s = scale * this.dpr, X0 = cx * this.dpr, Y0 = cy * this.dpr;
    const c = Math.cos(rotation), sn = Math.sin(rotation), ppu = ci.PixelsPerUnit;
    const ox = ci.CanvasOriginX - ci.CanvasWidth / 2, oy = ci.CanvasOriginY - ci.CanvasHeight / 2;
    const sx0 = X0 + s * c * ox - s * sn * oy, sy0 = Y0 + s * sn * ox + s * c * oy;

    // model units (y up) -> clip space, column-major
    const a = new Float32Array(16);
    a[0] = (2 / vw) * s * c * ppu;
    a[4] = (2 / vw) * s * sn * ppu;
    a[12] = (2 / vw) * sx0 - 1;
    a[1] = -(2 / vh) * s * sn * ppu;
    a[5] = (2 / vh) * s * c * ppu;
    a[13] = 1 - (2 / vh) * sy0;
    a[10] = 1;
    a[15] = 1;
    this.mvp.setMatrix(a);
    r.setMvpMatrix(this.mvp);
    r.setModelColor(this.color[0], this.color[1], this.color[2], this.color[3]);
    if (typeof r.setRenderState === 'function') r.setRenderState(gl.getParameter(gl.FRAMEBUFFER_BINDING), [0, 0, vw, vh]);
    r.drawModel();
  }
}

(window as any).L2DEngine = {
  version: 'cubism5-web-framework',
  create(canvas: HTMLCanvasElement, hooks: Hooks): Engine {
    startFramework();
    return new Engine(canvas, hooks);
  },
};
