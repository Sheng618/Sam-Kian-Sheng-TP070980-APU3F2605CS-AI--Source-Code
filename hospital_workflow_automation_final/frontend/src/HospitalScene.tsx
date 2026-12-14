import { Suspense, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from 'react';
import { Canvas, useFrame, useThree } from '@react-three/fiber';
import { OrbitControls, ContactShadows, Line } from '@react-three/drei';
import { PCFShadowMap, Vector3, type Group, type Mesh, OrthographicCamera } from 'three';
import type { OrbitControls as Controls } from 'three-stdlib';
import type { TraceStep } from './types';
import { departments, software, anchors, sceneCue, placeLabel, type Point, type LabelBox } from './sceneModel';
export { departments, departmentFor } from './sceneModel';
const noRaycast = () => {};
function Block({ at, size, color, children }: { at: [number, number, number]; size: [number, number, number]; color: string; children?: ReactNode }) {
  return <mesh position={at} castShadow receiveShadow><boxGeometry args={size} /><meshStandardMaterial color={color} roughness={.85} />{children}</mesh>;
}
function Chair({ x, z, rotate = 0, color = '#5a8390' }: { x: number; z: number; rotate?: number; color?: string }) {
  return <group position={[x, 0, z]} rotation={[0, rotate, 0]}>
    <Block at={[0, .55, 0]} size={[.7, .18, .65]} color={color} />
    <Block at={[0, .92, .3]} size={[.7, .68, .12]} color={color} />
    {[-.23, .23].flatMap(a => [-.23, .23].map(b => <Block key={`${a}:${b}`} at={[a, .25, b]} size={[.08, .5, .08]} color="#566871" />))}
  </group>;
}
function Desk({ x, z, color = '#e5d2af', monitor = false }: { x: number; z: number; color?: string; monitor?: boolean }) {
  return <group position={[x, 0, z]}>
    <Block at={[0, .95, 0]} size={[2.1, .18, 1.05]} color={color} />
    <Block at={[-.85, .45, 0]} size={[.16, .9, .85]} color="#677983" />
    <Block at={[.85, .45, 0]} size={[.16, .9, .85]} color="#677983" />
    {monitor && <><Block at={[.35, 1.4, .15]} size={[.8, .55, .12]} color="#29424c" /><Block at={[.35, 1.4, .07]} size={[.65, .4, .02]} color="#80c7b3" /><Block at={[.35, 1.12, .15]} size={[.12, .3, .12]} color="#506875" /></>}
    <Block at={[-.55, 1.08, -.12]} size={[.5, .03, .45]} color="#f8f6ee" />
  </group>;
}
function Bed({ x, z }: { x: number; z: number }) {
  return <group position={[x, 0, z]}>
    <Block at={[0, .5, 0]} size={[1.3, .2, 2.35]} color="#f7f6f0" />
    <Block at={[0, .66, -.32]} size={[1.18, .15, 1.62]} color="#6f9da9" />
    <Block at={[0, .68, .76]} size={[.8, .2, .43]} color="#f4f4ef" />
    <Block at={[0, .5, 1.18]} size={[1.36, .8, .12]} color="#7c9ba1" />
    <Block at={[0, .32, -1.18]} size={[1.36, .42, .12]} color="#7c9ba1" />
    {[-.48, .48].flatMap(a => [-.83, .83].map(b => <Block key={`${a}:${b}`} at={[a, .17, b]} size={[.12, .34, .12]} color="#526d78" />))}
    <Block at={[1.02, .98, .7]} size={[.12, 1.9, .12]} color="#839da3" />
    <Block at={[1.02, 1.73, .7]} size={[.6, .48, .16]} color="#f8f6f0" />
    <Block at={[1.02, 1.73, .6]} size={[.46, .32, .02]} color="#61aa95" />
  </group>;
}
function Shelf({ x, z }: { x: number; z: number }) {
  return <group position={[x, 0, z]}>
    <Block at={[0, 1.3, 0]} size={[2.45, 2.5, .6]} color="#8caca1" />
    {[.55, 1.3, 2.05].map((y, row) => <group key={y}>
      <Block at={[0, y, -.37]} size={[2.2, .57, .23]} color="#e5ebde" />
      {[-.76, -.25, .26, .77].map((a, i) => <Block key={a} at={[a, y, -.55]} size={[.29, .39, .25]} color={['#bfdcce', '#f2dfb5', '#dfcbd6', '#c4dbe2'][(i + row) % 4]} />)}
    </group>)}
  </group>;
}
function Tree({ x, z }: { x: number; z: number }) {
  return <group position={[x, -.04, z]}>
    <mesh position={[0, .82, 0]} castShadow><cylinderGeometry args={[.11, .2, 1.75, 5]} /><meshStandardMaterial color="#6d7164" /></mesh>
    <mesh position={[0, 2.05, 0]} castShadow><icosahedronGeometry args={[1.0, 0]} /><meshStandardMaterial color="#9ab698" /></mesh>
    <mesh position={[.5, 1.9, .22]} castShadow><icosahedronGeometry args={[.7, 0]} /><meshStandardMaterial color="#b1c6a9" /></mesh>
  </group>;
}
type Cue = ReturnType<typeof sceneCue>;


function Staff({ x, z, color, active, reduced, stepId, coat = false, rotate = 0 }: { x: number; z: number; color: string; active: boolean; reduced: boolean; stepId?: string; coat?: boolean; rotate?: number }) {
  const figure = useRef<Group>(null);
  const arm = useRef<Group>(null);
  const elapsed = useRef(0);
  useLayoutEffect(() => { figure.current?.traverse(child => { child.raycast = noRaycast; }); }, []);
  useEffect(() => { elapsed.current = 0; }, [stepId]);
  useFrame((_, delta) => {
    elapsed.current = Math.min(1.4, elapsed.current + delta);
    if (arm.current) arm.current.rotation.x = active && !reduced && elapsed.current < 1.4 ? .35 + Math.sin(elapsed.current / 1.4 * Math.PI * 4) * .3 : 0;
  });
  return <group ref={figure} position={[x, .1, z]} rotation={[0, rotate, 0]}>
    {active && <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, .03, 0]}><ringGeometry args={[.55, .72, 24]} /><meshBasicMaterial color="#23886e" /></mesh>}
    {[-.2, .2].map(a => <group key={a}><Block at={[a, .42, 0]} size={[.26, .8, .32]} color="#354e5b" /><Block at={[a, .08, -.07]} size={[.3, .16, .48]} color="#273d46" /></group>)}
    <Block at={[0, 1.08, 0]} size={[.82, .78, .42]} color={coat ? '#f8f7ec' : color} />
    <Block at={[0, 1.34, -.23]} size={[.22, .25, .035]} color={color} />
    <Block at={[.23, 1.2, -.25]} size={[.12, .16, .035]} color="#f0d695" />
    <mesh position={[0, 1.82, 0]} castShadow><sphereGeometry args={[.32, 10, 8]} /><meshStandardMaterial color="#c99876" roughness={.9} /></mesh>
    <mesh position={[0, 2, .03]} castShadow><sphereGeometry args={[.31, 10, 6, 0, Math.PI * 2, 0, Math.PI / 2]} /><meshStandardMaterial color="#4e4641" /></mesh>
    {[-.11, .11].map(x => <mesh key={x} position={[x, 1.85, -.295]}><sphereGeometry args={[.035, 6, 4]} /><meshStandardMaterial color="#35414a" /></mesh>)}
    <Block at={[-.52, 1.05, 0]} size={[.22, .68, .26]} color={coat ? '#f8f7ec' : color} />
    <group ref={arm} position={[.52, 1.37, 0]}><Block at={[0, -.3, 0]} size={[.22, .6, .26]} color={coat ? '#f8f7ec' : color} /><Block at={[0, -.66, 0]} size={[.2, .18, .23]} color="#c99876" /></group>
  </group>;
}
// Figures face local -Z. Staff behind counters face +Z; the technician faces
// the rear bench, and the observation nurse turns toward the adjacent bed.
const staffPositions: Record<string, { x: number; z: number; color: string; rotate: number; coat?: boolean }[]> = {
  patients: [{ x: .6, z: -1.9, color: '#548c85', rotate: Math.PI }],
  observations: [{ x: 0, z: 1.6, color: '#398ea5', rotate: Math.atan2(-1.55, 1.8) }],
  labs: [{ x: 1.3, z: .65, color: '#9873ad', coat: true, rotate: 0 }],
  pharmacy: [{ x: .3, z: -.65, color: '#7d9a50', coat: true, rotate: Math.PI }],
  scheduling: [{ x: -.9, z: -1.8, color: '#c28e62', coat: true, rotate: Math.PI }],
  insurance: [{ x: 0, z: -1.85, color: '#a77e8c', rotate: Math.PI }],
  handovers: [{ x: -1.65, z: -.65, color: '#398ea5', rotate: Math.PI }, { x: 1.65, z: -.65, color: '#607ca8', rotate: Math.PI }],
};
function Department({ room, cue, reduced, stepId, canNavigate, onNavigate }: { room: typeof departments[number]; cue: Cue; reduced: boolean; stepId?: string; canNavigate: () => boolean; onNavigate?: (id: string) => void }) {
  const [hover, setHover] = useState(false);
  const active = cue.department === room.id;
  const { id, x, z, w, d, color } = room;
  return <group position={[x, 0, z]} onClick={onNavigate && (e => { e.stopPropagation(); if (e.delta <= 5 && canNavigate()) onNavigate(id); })}
    onPointerOver={onNavigate && (e => { e.stopPropagation(); setHover(true); })} onPointerOut={() => setHover(false)}>
    <Block at={[0, -.03, 0]} size={[w, .18, d]} color={active || hover ? '#88c6b4' : color} />
    {(active || hover) && <Line points={[[-w / 2, .09, -d / 2], [w / 2, .09, -d / 2], [w / 2, .09, d / 2], [-w / 2, .09, d / 2], [-w / 2, .09, -d / 2]]} color="#2c7c68" lineWidth={2} raycast={noRaycast} />}
    {id !== 'handovers' && <>
      <Block at={[0, 1.12, -d / 2]} size={[w, 2.3, .16]} color="#edeae3" />
      <Block at={[-w / 2, 1.12, 0]} size={[.16, 2.3, d]} color="#e1e5df" />
      <Block at={[w / 2, .4, 0]} size={[.12, .8, d]} color="#e6e5db" />
      <Block at={[0, 2.3, -d / 2]} size={[w + .2, .13, .28]} color="#637f80" />
      <Block at={[0, 1.4, -d / 2 + .12]} size={[1.9, .7, .08]} color="#aec8c7" />
    </>}
    {id === 'observations' && <><Bed x={-1.8} z={-.2} /><Bed x={1.55} z={-.2} /></>}
    {id === 'patients' && <><Desk x={.6} z={-.5} monitor /><Chair x={.6} z={.8} /><Chair x={-2.1} z={1.2} /><Chair x={-2.1} z={-.2} /></>}
    {id === 'labs' && <><Desk x={-1.3} z={-.9} color="#faf8f0" /><Desk x={1.3} z={-.9} color="#faf8f0" />
      {[-2, -1.2, .7, 1.5, 2].map((a, i) => <mesh key={a} position={[a, 1.26, -.9]} castShadow><cylinderGeometry args={[.13, .2, .4, 6]} /><meshStandardMaterial color={i % 2 ? '#b39ac3' : '#89b7b4'} /></mesh>)}
      <Block at={[-1.2, 1.32, -.25]} size={[.55, .55, .5]} color="#557480" />
    </>}
    {id === 'pharmacy' && <><Shelf x={0} z={-2.35} /><Desk x={.3} z={.6} monitor /><Chair x={-2.2} z={1.5} /></>}
    {id === 'scheduling' && <><Desk x={-.9} z={-.5} /><Chair x={-.9} z={.7} /><Block at={[2.05, .5, .2]} size={[1.15, .25, 2.6]} color="#f9f4e9" /><Block at={[2.05, .67, -.3]} size={[1.06, .12, 1.45]} color="#ceb496" /></>}
    {id === 'insurance' && <><Desk x={0} z={-.6} monitor /><Chair x={0} z={.7} /><Block at={[2.4, 1, -1.2]} size={[.75, 1.9, 1.1]} color="#ac959b" /><Chair x={-2} z={.4} /></>}
    {id === 'handovers' && <>
      <Block at={[0, .65, 1.1]} size={[5.8, 1.3, .6]} color="#b4a371" />
      <Block at={[-2.9, .65, .5]} size={[.5, 1.3, 1.8]} color="#b4a371" />
      <Block at={[2.9, .65, .5]} size={[.5, 1.3, 1.8]} color="#b4a371" />
      <Desk x={-1.65} z={.45} monitor /><Desk x={1.65} z={.45} monitor />
    </>}
    {staffPositions[id].map((person, i) => <Staff key={i} {...person} active={active && cue.staff} reduced={reduced} stepId={stepId} />)}
    {active && !cue.staff && <mesh position={[0, 2.5, 0]} raycast={noRaycast}><octahedronGeometry args={[.32]} /><meshStandardMaterial color="#286f78" emissive="#3c9d91" emissiveIntensity={.4} /></mesh>}
  </group>;
}
function SoftwarePlatform({ node, active, onNavigate, canNavigate }: { node: typeof software[number]; active: boolean; onNavigate?: (id: string) => void; canNavigate: () => boolean }) {
  const [hover, setHover] = useState(false);
  const color = active || hover ? '#36aa91' : node.color;
  return <group position={[node.x, 0, node.z]} onClick={onNavigate && (e => { e.stopPropagation(); if (e.delta <= 5 && canNavigate()) onNavigate(node.target); })} onPointerOver={onNavigate && (e => { e.stopPropagation(); setHover(true); })} onPointerOut={() => setHover(false)}>
    <Block at={[0, .15, 0]} size={[5.6, .4, 5.8]} color="#bdcbd0" />
    <Block at={[0, .4, 0]} size={[5, .15, 5.2]} color={active || hover ? '#b0d8cb' : '#e1e6e5'} />
    {node.id === 'coordinator' ? <>
      <Block at={[0, 1.05, 0]} size={[1.4, 1.2, 1.4]} color="#344f5a" />
      <mesh position={[0, 2.1, 0]} castShadow><cylinderGeometry args={[.8, .8, 1, 8]} /><meshStandardMaterial color={color} /></mesh>
      {[[-1.7, -1.4], [1.7, -1.4], [0, 1.7]].map(([x, z]) => <group key={`${x}:${z}`}>
        <Line points={[[0, 1.7, 0], [x, .9, z]]} color={color} lineWidth={4} raycast={noRaycast} />
        <Block at={[x, .85, z]} size={[.85, .8, .85]} color="#476873" /><Block at={[x, 1.3, z]} size={[.65, .12, .65]} color={color} />
      </group>)}
    </> : <>
      <Block at={[0, .8, .25]} size={[3.7, .55, 1.6]} color="#657683" />
      <Block at={[0, 1.4, .45]} size={[.35, 1, .35]} color="#435b69" />
      <group position={[0, 2.2, .25]} rotation={[-.16, Math.PI, 0]}>
        <Block at={[0, 0, 0]} size={[3.8, 2.2, .25]} color="#354d60" />
        <Block at={[0, 0, -.15]} size={[3.4, 1.85, .04]} color="#e3e5ef" />
        {[-1.15, -.45, .25, .95].map((x, i) => <Block key={x} at={[x, -.4 + i * .14, -.2]} size={[.35, .35 + i * .28, .05]} color={color} />)}
        <Block at={[-.3, .62, -.2]} size={[2.4, .12, .05]} color="#7f92a6" />
      </group>
    </>}
  </group>;
}
function Pulse({ cue, reduced, stepId }: { cue: Cue; reduced: boolean; stepId?: string }) {
  const mesh = useRef<Mesh>(null);
  const elapsed = useRef(0);
  const endpoint = new Vector3(...(anchors[cue.route?.[1] || cue.department] || [0, 0, 0]));
  const origin = new Vector3(...(anchors[cue.route?.[0] || cue.department] || [0, 0, 0]));
  useEffect(() => { elapsed.current = 0; }, [stepId]);
  useFrame((_, delta) => {
    elapsed.current = Math.min(1.4, elapsed.current + delta);
    if (!mesh.current) return;
    mesh.current.visible = !!cue.department && (reduced || elapsed.current < 1.4);
    mesh.current.position.copy(origin).lerp(endpoint, reduced ? 1 : elapsed.current / 1.4);
  });
  if (!cue.department) return null;
  const direction = endpoint.clone().sub(origin).normalize();
  return <>
    {cue.route && <><Line points={[origin, endpoint]} color="#358d80" lineWidth={2} dashed dashSize={.35} gapSize={.2} raycast={noRaycast} /><arrowHelper args={[direction, origin, origin.distanceTo(endpoint), '#358d80', .7, .4]} raycast={noRaycast} /></>}
    <mesh ref={mesh} raycast={noRaycast}><sphereGeometry args={[.23, 8, 8]} /><meshStandardMaterial color="#24a98e" emissive="#36bd9d" emissiveIntensity={.4} /></mesh>
  </>;
}
function Hospital({ step, overlay, reduced, onNavigate, canNavigate, canOpenWorkspace }: { step?: TraceStep; overlay: boolean; reduced: boolean; onNavigate: (id: string) => void; canNavigate: () => boolean; canOpenWorkspace: (id: string) => boolean }) {
  const cue = sceneCue(step);
  const softwareStep = software.some(node => node.id === cue.department);
  return <group>
    <Block at={[0, -.66, 0]} size={[29, 1.15, 25]} color="#53696a" />
    <Block at={[0, -.15, 0]} size={[29.2, .16, 25.2]} color="#c8d5c5" />
    <Block at={[0, -.01, 0]} size={[27, .13, 22]} color="#f0eee6" />
    {[-3, 3].map(z => <Block key={z} at={[0, .08, z]} size={[26, .04, .4]} color="#d8d9ca" />)}
    <Block at={[0, .02, 11.5]} size={[4, .1, 1.8]} color="#d4d5c8" />
    {departments.map(room => <Department key={room.id} room={room} cue={cue} reduced={reduced} stepId={step?.id} onNavigate={canOpenWorkspace(room.id) ? onNavigate : undefined} canNavigate={canNavigate} />)}
    {[[-13.4, -11.5], [13.4, -11.5], [-13.4, 11.5], [13.4, 11.5]].map(([x, z]) => <Tree key={`${x}:${z}`} x={x} z={z} />)}
    {overlay && software.map(node => <SoftwarePlatform key={node.id} node={node} active={cue.department === node.id} onNavigate={canOpenWorkspace(node.target) ? onNavigate : undefined} canNavigate={canNavigate} />)}
    {/* Hiding the software layer also hides all routes to its absent nodes. */}
    {(overlay || (!softwareStep && !cue.route)) && <Pulse cue={cue} reduced={reduced} stepId={step?.id} />}
  </group>;
}
export default function HospitalScene({ step, overlay, reduced, onNavigate, onFailure, canOpenWorkspace, resetView }: { step?: TraceStep; overlay: boolean; reduced: boolean; onNavigate: (id: string) => void; onFailure: () => void; canOpenWorkspace: (id: string) => boolean; resetView?: RefObject<(() => void) | null> }) {
  const controls = useRef<Controls>(null);
  useImperativeHandle(resetView, () => () => controls.current?.reset(), []);
  const labels = useRef<Record<string, HTMLElement | null>>({});
  const leaders = useRef<Record<string, SVGLineElement | null>>({});
  const pointer = useRef<{ x: number; y: number; moved: boolean } | null>(null);
  const cue = sceneCue(step);
  const canNavigate = () => !pointer.current?.moved;
  const nodes = [...departments, ...(overlay ? software : [])];
  return <div className="hospital-visual">
    <div className="scene-container" aria-label="Interactive cutaway hospital. Use the department navigation buttons for keyboard access."
      onPointerDownCapture={e => { pointer.current = { x: e.clientX, y: e.clientY, moved: false }; }}
      onPointerMoveCapture={e => { const start = pointer.current; if (start && Math.hypot(e.clientX - start.x, e.clientY - start.y) > 5) start.moved = true; }}>
      <Canvas orthographic camera={{ position: HOME_POSITION, zoom: 12, near: .1, far: 160 }} dpr={[1, 1.5]} shadows={{ type: PCFShadowMap }}>
        <color attach="background" args={['#dce7e5']} /><ambientLight intensity={1.15} />
        <directionalLight position={[-15, 28, 12]} intensity={2.5} castShadow shadow-mapSize={[1024, 1024]} shadow-camera-left={-35} shadow-camera-right={35} shadow-camera-top={30} shadow-camera-bottom={-30} shadow-bias={-.001} />
        <Suspense fallback={null}><Hospital step={step} overlay={overlay} reduced={reduced} onNavigate={onNavigate} canNavigate={canNavigate} canOpenWorkspace={canOpenWorkspace} /><ContactShadows position={[0, -1.25, 0]} opacity={.3} scale={65} blur={2.5} far={8} /></Suspense>
        <OrbitControls ref={controls} makeDefault target={HOME_TARGET} minZoom={5} maxZoom={45} maxPolarAngle={Math.PI / 2.3} minPolarAngle={.3} enablePan={false} enableDamping={!reduced} />
        <FitCamera controls={controls} />
        <ContextLoss onFailure={onFailure} />
        <ProjectLabels labels={labels} leaders={leaders} overlay={overlay} />
      </Canvas>
      <svg className="scene-leaders" aria-hidden="true">{nodes.map(node => <line key={node.id} ref={element => { leaders.current[node.id] = element; }} />)}</svg>
      <div className="scene-labels">
        {nodes.map(node => {
          const target = 'target' in node ? node.target : node.id;
          const available = canOpenWorkspace(target);
          const Label = available ? 'button' : 'span';
          const kind = 'target' in node ? 'agent-label' : 'room-label';
          return <Label key={node.id} ref={element => { labels.current[node.id] = element; }}
            className={`${kind} ${cue.department === node.id ? 'room-active' : ''}`} aria-current={cue.department === node.id ? 'location' : undefined} onClick={available ? e => { if (e.detail === 0 || canNavigate()) onNavigate(target); } : undefined}>
            {'target' in node ? null : <span className="room-dot" style={{ background: node.color }} />}{node.name}
          </Label>;
        })}
      </div>
    </div>
  </div>;
}
function ProjectLabels({ labels, leaders, overlay }: { labels: RefObject<Record<string, HTMLElement | null>>; leaders: RefObject<Record<string, SVGLineElement | null>>; overlay: boolean }) {
  const point = useRef(new Vector3());
  useFrame(({ camera, size }) => {
    const nodes = [departments.find(room => room.id === 'handovers')!, ...departments.filter(room => room.id !== 'handovers'), ...(overlay ? software : [])];
    const placed: LabelBox[] = [];
    nodes.forEach(node => {
      const element = labels.current[node.id], leader = leaders.current[node.id];
      if (!element || !leader) return;
      const anchor: Point = [node.x, node.id === 'handovers' ? 4.2 : 3.6, node.z];
      const projected = point.current.set(...anchor).project(camera);
      const x = (projected.x * .5 + .5) * size.width;
      const y = (-projected.y * .5 + .5) * size.height;
      const visible = projected.z >= -1 && projected.z <= 1 && x >= 0 && x <= size.width && y >= 0 && y <= size.height;
      const box = visible ? placeLabel({ x, y, width: element.offsetWidth, height: element.offsetHeight }, placed, size.width, size.height) : undefined;
      element.style.visibility = box ? 'visible' : 'hidden';
      leader.style.visibility = box && Math.hypot(box.x - x, box.y - y) > 8 ? 'visible' : 'hidden';
      if (!box) return;
      placed.push(box);
      element.style.left = `${box.x}px`; element.style.top = `${box.y}px`;
      leader.setAttribute('x1', `${x}`); leader.setAttribute('y1', `${y}`);
      leader.setAttribute('x2', `${box.x}`); leader.setAttribute('y2', `${box.y}`);
    });
  });
  return null;
}
function ContextLoss({ onFailure }: { onFailure: () => void }) {
  const gl = useThree(state => state.gl);
  useEffect(() => {
    const failed = () => onFailure();
    gl.domElement.addEventListener('webglcontextlost', failed);
    return () => gl.domElement.removeEventListener('webglcontextlost', failed);
  }, [gl, onFailure]);
  return null;
}
const HOME_POSITION: Point = [25, 36, 42];
const HOME_TARGET: Point = [3.2, .5, 0];
// Include the outer base, raised room labels, and both software platforms.
const framingCorners = [
  { x: [-14.6, 14.6], y: [-1.25, 3.8], z: [-12.6, 12.6] },
  { x: [15.2, 20.8], y: [0, 3.8], z: [-7.9, 6.9] },
].flatMap(box => box.x.flatMap(x => box.y.flatMap(y => box.z.map(z => new Vector3(x, y, z)))));

function fitZoom(camera: OrthographicCamera, width: number, height: number) {
  const view = new Vector3();
  let halfWidth = 0;
  let halfHeight = 0;
  camera.updateMatrixWorld();
  for (const corner of framingCorners) {
    view.copy(corner).applyMatrix4(camera.matrixWorldInverse);
    halfWidth = Math.max(halfWidth, Math.abs(view.x));
    halfHeight = Math.max(halfHeight, Math.abs(view.y));
  }
  return Math.min((width - 34) / (2 * halfWidth), (height - 44) / (2 * halfHeight));
}

function FitCamera({ controls }: { controls: RefObject<Controls | null> }) {
  const { camera, size } = useThree();
  const fittedOnce = useRef(false);
  useLayoutEffect(() => {
    if (size.width < 40 || size.height < 50) return;
    const orbit = controls.current;
    if (!orbit) return;
    const fitted = camera as OrthographicCamera;
    const home = new OrthographicCamera();
    home.position.set(...HOME_POSITION);
    home.lookAt(...HOME_TARGET);
    const homeZoom = fitZoom(home, size.width, size.height);
    fitted.zoom = fittedOnce.current ? Math.min(homeZoom, fitZoom(fitted, size.width, size.height)) : homeZoom;
    fittedOnce.current = true;
    fitted.updateProjectionMatrix();
    orbit.minZoom = Math.min(5, fitted.zoom);
    orbit.maxZoom = Math.max(45, homeZoom * 2);
    orbit.position0.copy(home.position);
    orbit.target0.set(...HOME_TARGET);
    orbit.zoom0 = homeZoom;
  }, [camera, size.width, size.height, controls]);
  return null;
}
