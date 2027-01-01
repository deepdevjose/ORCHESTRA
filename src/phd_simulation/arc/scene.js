import * as T from './three.js'

// Coordinates stay in Gazebo's Z-up frame. Each mesh rotates in its own joint.
export async function mount(host, choose){
  const spec=await fetch('/twin/assembly').then(r=>r.json())
  const loader=new T.STLLoader()
  const parts=await Promise.all(spec.chain.map(link=>loader.loadAsync('/twin/'+link.mesh)))
  const renderer=new T.WebGLRenderer({antialias:true,alpha:false})
  renderer.setPixelRatio(Math.min(devicePixelRatio,1.6))
  renderer.shadowMap.enabled=true
  renderer.shadowMap.type=T.PCFSoftShadowMap
  const canvas=renderer.domElement
  canvas.setAttribute('aria-label','Simulated SIASUN welding line. Drag to rotate, scroll to zoom.')
  host.prepend(canvas)
  const scene=new T.Scene()
  scene.background=new T.Color(0x16283b)
  const camera=new T.PerspectiveCamera(30,1,.05,100)
  camera.up.set(0,0,1)
  const orbit=new T.OrbitControls(camera,canvas)
  orbit.minDistance=2.3
  orbit.maxDistance=24
  orbit.maxPolarAngle=Math.PI*.48
  orbit.enablePan=false
  const center=new T.Vector3(-1.1,.75,1)
  let focused=null
  function reset(){
    focused=null
    const distance=Math.max(11.45,21/camera.aspect)
    camera.position.copy(center).add(new T.Vector3(1,-.30,1.35).normalize().multiplyScalar(distance))
    orbit.target.copy(center)
    orbit.update()
  }
  const resize=new ResizeObserver(()=>{
    const {clientWidth:w,clientHeight:h}=host
    if(!w||!h)return
    renderer.setSize(w,h,false)
    camera.aspect=w/h
    camera.updateProjectionMatrix()
    reset()
  })
  resize.observe(host)
  scene.add(new T.HemisphereLight(0xf5fbff,0x9aafd3,1.85))
  const sun=new T.DirectionalLight(0xfff3d9,2.6)
  sun.position.set(4,-4,10)
  sun.castShadow=true
  Object.assign(sun.shadow.camera,{left:-7,right:7,bottom:-7,top:7,near:.1,far:24})
  sun.shadow.mapSize.set(1024,1024)
  sun.shadow.normalBias=.008
  scene.add(sun)
  const rim=new T.DirectionalLight(0xaacfff,1.85)
  rim.position.set(-3,4,5)
  scene.add(rim)
  const mat=color=>new T.MeshStandardMaterial({color,roughness:.56,metalness:.22})
  const steel=mat(0x98adbf),dark=mat(0x233648),white=mat(0xeaf3ff),orange=mat(0xff7515)
  const yellow=mat(0xffb335)
  const cube=new T.BoxGeometry(1,1,1)
  function mesh(parent,geometry,material,xyz){
    const m=new T.Mesh(geometry,material)
    m.position.fromArray(xyz)
    m.castShadow=m.receiveShadow=true
    parent.add(m)
    return m
  }
  function box(parent,xyz,dims,material){
    const b=mesh(parent,cube,material,xyz)
    b.scale.fromArray(dims)
    return b
  }
  function group(parent,xyz,angles=[0,0,0]){
    const g=new T.Group()
    g.position.fromArray(xyz)
    g.rotation.set(...angles,'ZYX')
    parent.add(g)
    return g
  }
  box(scene,[-1,.75,-.07],[70,70,.12],mat(0x324659)).castShadow=false
  const grid=new T.GridHelper(40,80,0x44576b,0x425467)
  grid.rotation.x=Math.PI/2
  scene.add(grid)
  for(const x of [-3.54,1.34]){
    box(scene,[x,.75,.003],[.046,10.6,.008],yellow)
    for(let j=0;j<24;j++)box(scene,[x+(x<0?-.17:.17),-4.35+j*.44,.002],[.05,.21,.007],white)
  }
  for(const y of [-4.55,6.05])box(scene,[-1.1,y,0],[4.9,.048,.01],yellow)
  for(const item of spec.props){
    const p=group(scene,item.pose.slice(0,3),item.pose.slice(3))
    const o=group(p,item.offset.slice(0,3),item.offset.slice(3))
    const isTube=item.link.startsWith('tube_')
    const material=isTube?({body:steel,band:yellow,cap:white,base:dark}[item.part]||steel):
                   item.link==='belt_surface'?dark:steel
    if(item.size.length===3)box(o,[0,0,0],item.size,material)
    else {
      const [r,h]=item.size
      mesh(o,new T.CylinderGeometry(r,r,h,32),material,[0,0,0]).rotation.x=Math.PI/2
    }
  }
  for(let j=0;j<45;j++)box(scene,[-1.1,-3.6+j*.2,.652],[.94,.014,.008],steel)
  for(const x of [-1.6,-.6])box(scene,[x,.75,.63],[.035,8.9,.065],yellow)
  const rigs=spec.bases.map((pose,i)=>{
    const base=group(scene,pose.slice(0,3),pose.slice(3))
    base.userData.robot=i
    box(base,[0,0,0],[.5,.5,.5],dark)
    box(base,[0,0,.23],[.59,.59,.06],steel)
    const light=new T.MeshBasicMaterial({color:0x45bbff})
    box(base,[0,0,-.19],[.58,.58,.045],light)
    const pad=box(base,[0,0,-.255],[.88,.88,.045],mat(0x526882))
    const joints=[]
    let node=base
    spec.chain.forEach((link,k)=>{
      const frame=group(node,link.xyz,link.rpy)
      node=group(frame,[0,0,0])
      if(k)joints.push({node,axis:new T.Vector3(...link.axis),angle:undefined})
      const part=mesh(node,parts[k],[dark,orange,orange,white,orange,white,dark][k],link.offset)
      part.scale.fromArray(link.scale)
    })
    // Illustrative torch extension beyond the supplied flange.
    const nozzle=mesh(node,new T.CylinderGeometry(.018,.036,.105,14),dark,[.062,0,0])
    nozzle.rotation.z=-Math.PI/2
    const arc=mesh(node,new T.CylinderGeometry(.016,.004,.052,10),new T.MeshBasicMaterial({color:0x80faff}),[.14,0,0])
    arc.rotation.z=-Math.PI/2
    const label=document.createElement('button')
    label.className='cell-tag'
    label.onclick=()=>choose(i)
    host.append(label)
    const anchor=new T.Vector3(pose[0]+(i<3?-.5:.71),pose[1],i<3?2.25:.28)
    return {base,joints,pad,arc,label,anchor,light}
  })
  const ray=new T.Raycaster()
  let start
  canvas.onpointerdown=e=>{start=[e.clientX,e.clientY]}
  canvas.onclick=e=>{
    if(!start||Math.hypot(e.clientX-start[0],e.clientY-start[1])>5)return
    const b=canvas.getBoundingClientRect()
    ray.setFromCamera(new T.Vector2(2*(e.clientX-b.left)/b.width-1,1-2*(e.clientY-b.top)/b.height),camera)
    let hit=ray.intersectObjects(rigs.map(r=>r.base),true)[0]?.object
    while(hit && hit.userData.robot===undefined)hit=hit.parent
    if(hit)choose(hit.userData.robot)
  }
  let online=false, last=0, dirty=true
  orbit.addEventListener('change',()=>{dirty=true})
  function update(rows,selected,connected){
    if(focused!==null && selected!==focused)focus(selected)
    online=connected
    dirty=true
    rigs.forEach((rig,i)=>{
      const r=rows[i],mode=r.arm.mode
      rig.angles=r.arm.angles
      rig.arc.visible=online && !!r.sensors.welding
      rig.light.color.set(!online?0x879ca8:r.sensors.alarm_code?0xff3548:rig.arc.visible?0x24eda9:r.sensors.servo?0x55baff:0xffb833)
      rig.pad.material.color.set(i===selected?0x087fff:0x526882)
      rig.label.classList.toggle('chosen',i===selected)
      rig.label.textContent='A0'+(i+1)+' · '+(!online?'OFFLINE':mode.startsWith('welding')?'WELD':mode.toUpperCase())
      rig.label.style.setProperty('--lamp','#'+rig.light.color.getHexString())
    })
  }
  function draw(time){
    requestAnimationFrame(draw)
    if(document.hidden || !rigs[0].angles || time-last<32)return
    const dt=Math.min(.1,(time-last)/1000)
    last=time
    let moving=false
    if(online)for(const rig of rigs){
      rig.joints.forEach((j,k)=>{
        const goal=rig.angles[k]
        if(j.angle===undefined)j.angle=goal
        const diff=goal-j.angle
        const step=Math.min(Math.abs(diff)*(1-Math.exp(-7*dt)),dt*2.5)
        j.angle=Math.abs(diff)<.001?goal:j.angle+Math.sign(diff)*step
        if(diff!==0)moving=true
        j.node.quaternion.setFromAxisAngle(j.axis,j.angle)
      })
    }
    if(!moving&&!dirty)return
    dirty=false
    renderer.render(scene,camera)
    for(const [i,rig] of rigs.entries()){
      const p=rig.anchor.clone().project(camera)
      if(focused!==null){
        rig.label.hidden=focused!==i
        rig.label.style.left='5.8rem'
        rig.label.style.top='4.4rem'
        continue
      }
      rig.label.style.left=(p.x+1)*50+'%'
      rig.label.style.top=(1-p.y)*50+'%'
      rig.label.hidden=p.z>1||p.z< -1
    }
  }
  requestAnimationFrame(draw)
  function focus(i){
    focused=i
    orbit.target.copy(rigs[i].base.position).add(new T.Vector3(i<3?.45:-.45,0,.9))
    camera.position.copy(orbit.target).add(new T.Vector3(i<3?-2.4:2.4,-4,2))
    orbit.update()
  }
  return {update,reset,focus}
}
