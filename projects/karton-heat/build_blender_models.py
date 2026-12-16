"""Build three editable Blender scenes. Run in Blender 4.2+ Scripting workspace.

All dimensional parameters are in model_config.json beside this file.
Objects tagged UNVERIFIED are component envelopes, not supplier CAD.
Run: blender --background --python build_blender_models.py
Environment HEATER_RENDER=0 skips preview rendering. HEATER_ONLY selects one model.
"""
import bpy, math, json, os, sys, struct
from pathlib import Path
from mathutils import Vector

ROOT = Path(__file__).resolve().parent
CFG = json.loads((ROOT / 'model_config.json').read_text(encoding='utf-8'))
MM = 0.001
PRINT = []
M = {}
ALL_REPORTS=[]

def collection(name):
    c=bpy.data.collections.new(name); bpy.context.scene.collection.children.link(c); return c

def place(o, col, name, material=None, print_part=False):
    o.name=name
    for c in list(o.users_collection): c.objects.unlink(o)
    col.objects.link(o)
    if material: o.data.materials.append(M[material])
    if print_part:
        o['status']='FITTING PROTOTYPE - validate dimensions and temperature before use'
        o['manufacturing']='FDM exterior or frame; engineering not validated'
        PRINT.append(o)
    return o

def cube(name, loc, size, mat, col, bevel=0.8, print_part=False):
    bpy.ops.mesh.primitive_cube_add(size=1, location=Vector(loc)*MM)
    o=bpy.context.object; o.dimensions=Vector(size)*MM
    bpy.ops.object.transform_apply(location=False,rotation=False,scale=True)
    place(o,col,name,mat,print_part)
    if bevel:
        m=o.modifiers.new('Soft manufactured edges','BEVEL');m.width=bevel*MM;m.segments=3
        m=o.modifiers.new('Weighted surface normals','WEIGHTED_NORMAL')
    return o

def cylinder(name,loc,radius,depth,mat,col,axis='Z',vertices=48):
    bpy.ops.mesh.primitive_cylinder_add(vertices=vertices,radius=radius*MM,depth=depth*MM,location=Vector(loc)*MM)
    o=bpy.context.object
    if axis=='Y': o.rotation_euler[0]=math.pi/2
    if axis=='X': o.rotation_euler[1]=math.pi/2
    place(o,col,name,mat)
    m=o.modifiers.new('Edge fillet','BEVEL');m.width=.6*MM;m.segments=2
    for p in o.data.polygons:p.use_smooth=True
    return o

def tube(name,points,radius,mat,col):
    c=bpy.data.curves.new(name,'CURVE');c.dimensions='3D';c.resolution_u=16;c.bevel_depth=radius*MM;c.bevel_resolution=4
    s=c.splines.new('BEZIER');s.bezier_points.add(len(points)-1)
    for b,co in zip(s.bezier_points,points):b.co=Vector(co)*MM;b.handle_left_type='AUTO';b.handle_right_type='AUTO'
    o=bpy.data.objects.new(name,c);col.objects.link(o);o.data.materials.append(M[mat]);return o

def text_obj(body,loc,size,mat,col,rotation=(math.pi/2,0,0)):
    c=bpy.data.curves.new('Label '+body,'FONT');c.body=body;c.size=size*MM;c.align_x='CENTER';c.extrude=.02*MM
    o=bpy.data.objects.new(body,c);col.objects.link(o);o.location=Vector(loc)*MM;o.rotation_euler=rotation;c.materials.append(M[mat]);return o

def make_mat(name,color,metal=0,rough=.4,transmission=0,alpha=1):
    m=bpy.data.materials.new(name);m.diffuse_color=(*color,alpha);m.use_nodes=True
    p=m.node_tree.nodes.get('Principled BSDF');p.inputs['Base Color'].default_value=(*color,alpha);p.inputs['Metallic'].default_value=metal;p.inputs['Roughness'].default_value=rough
    p.inputs['Transmission Weight'].default_value=transmission
    p.inputs['IOR'].default_value=1.47 if transmission else 1.45
    return m

def setup(title):
    global PRINT,M
    bpy.ops.object.select_all(action='SELECT');bpy.ops.object.delete(use_global=False)
    for c in list(bpy.data.collections):
        if not c.objects: bpy.data.collections.remove(c)
    PRINT=[]
    M={
       'charcoal':make_mat('ASA - graphite concept',(.012,.016,.023),0,.48),
       'ivory':make_mat('ASA - warm ivory concept',(.64,.63,.57),0,.32),
       'orange':make_mat('ASA - burnt orange accent',(.72,.15,.035),0,.33),
       'black':make_mat('Purchased black anodised metal',(.018,.023,.026),.55,.33),
       'metal':make_mat('Purchased aluminium',(.55,.60,.63),.82,.25),
       'brass':make_mat('Purchased brass fittings',(.62,.34,.10),.78,.23),
       'pcb':make_mat('UNVERIFIED PCB visual',(.025,.21,.09),.15,.48),
       'gold':make_mat('Connector contacts',(.63,.44,.08),.8,.23),
       'glass':make_mat('Purchased clear tank - compatibility pending',(.93,.985,1),0,.035,1),
       'fluid':make_mat('Dielectric fluid - illustrative fill only',(1,.69,.20),0,.08,.96),
       'hose':make_mat('Purchased hose - compatibility pending',(.72,.82,.84),0,.12,.82),
       'rubber':make_mat('Purchased silicone / rubber feet',(.012,.017,.02),0,.75),
       'white':make_mat('Printed labels',(.83,.88,.91),0,.42),
       'led':make_mat('Status light',(.98,.31,.035),0,.22),
       'ground':make_mat('Studio surface',(.055,.072,.093),.05,.47)
    }
    p=M['led'].node_tree.nodes.get('Principled BSDF');p.inputs['Emission Color'].default_value=(1,.15,.01,1);p.inputs['Emission Strength'].default_value=2
    sc=bpy.context.scene;sc.unit_settings.system='METRIC';sc.unit_settings.length_unit='MILLIMETERS';sc.unit_settings.scale_length=1
    sc['engineering_status']=CFG['engineering_status'];sc['model_title']=title
    sc['dimensions_source']='model_config.json; donor assembled dimensions reference, component envelopes unverified'
    sc.render.engine='CYCLES';sc.cycles.samples=32;sc.cycles.use_denoising=True
    sc.render.resolution_x=1600;sc.render.resolution_y=1200;sc.render.resolution_percentage=100
    sc.render.image_settings.file_format='PNG';sc.render.film_transparent=False
    sc.view_settings.view_transform='AgX'
    sc.world.color=(.1,.1,.1);sc.world.use_nodes=True
    sc.world.node_tree.nodes['Background'].inputs[0].default_value=(.16,.20,.26,1)
    sc.world.node_tree.nodes['Background'].inputs[1].default_value=.35
    return sc

def fan(name,loc,diam,col):
    x,y,z=loc;r=diam/2
    # Open fan frame consists of four solid purchased members, not a blocked plate.
    for xx in [-1,1]:cube(name+' frame side',(x+xx*(r-4),y,z),(8,25,diam),'black',col,2)
    for zz in [-1,1]:cube(name+' frame cross',(x,y,z+zz*(r-4)),(diam-16,25,8),'black',col,2)
    cylinder(name+' hub',loc,diam*.16,20,'black',col,'Y')
    for a in range(7):
        angle=2*math.pi*a/7
        xx=x+math.cos(angle)*diam*.285;zz=z+math.sin(angle)*diam*.285
        blade=cube(name+' blade',(xx,y+3,zz),(diam*.33,5,diam*.15),'black',col,2)
        blade.rotation_euler[1]=-angle+.35
    for xx in [-1,1]:
      for zz in [-1,1]:cylinder(name+' screw',(x+xx*(r-7),y-14,z+zz*(r-7)),2.2,2,'metal',col,'Y',24)

def port_panel(loc,col,reverse=False):
    previous=set(bpy.data.objects)
    x,y,z=loc
    cube('WiFi bridge purchased UNVERIFIED',(x,y+20,z),(50,35,30),'black',col,3)
    cube('Ethernet RJ45 metal frame',(x,y-1,z+4),(16,8,14),'metal',col,1)
    cube('Ethernet socket opening',(x,y-5.5,z+4),(12,2,9),'black',col,.3)
    for i in range(8):cube('RJ45 pin',(x-4.2+i*1.2,y-7,z+7),(.45,1,3),'gold',col,.1)
    cylinder('Status button',(x+27,y,z+4),4,5,'orange',col,'Y')
    text_obj('LAN   Wi-Fi',(x+5,y-6,z-12),5,'white',col)
    if reverse:
      for o in set(bpy.data.objects)-previous:
        o.location.x=2*x*MM-o.location.x;o.location.y=2*y*MM-o.location.y
        o.rotation_euler.z+=math.pi

def board(name,center,col,width=55,height=170,immersed=False):
    x,y,z=center
    o=cube(name+' PCB UNVERIFIED',(x,y,z),(width,3,height),'pcb',col,.5)
    o['dimensions']='Illustrative placeholder: measure donor board and original heatsinks'
    # Three ASIC heatsink zones, visually distinct purchased heatsinks.
    for j in range(3):
        zz=z-height*.29+j*height*.29
        cube(name+' purchased heatsink base',(x,y-6,zz),(width-10,6,height*.245),'metal',col,.4)
        for k in range(12):cube(name+' aluminium fin',(x-(width-12)/2+k*(width-12)/11,y-14,zz),(1,13,height*.23),'metal',col,.15)
        for xx in [-1,1]:
            cylinder(name+' mounting screw',(x+xx*(width/2-4),y-3,zz),1.8,2,'metal',col,'Y',16)
    cube(name+' power connector',(x,y,z+height/2-8),(18,12,10),'ivory',col,.5)
    cube(name+' data connector',(x,y,z-height/2+7),(20,9,5),'black',col,.5)

def psu(center,col):
    x,y,z=center
    o=cube('Purchased PSU APW3++ envelope UNVERIFIED',(x,y,z),(220,110,62),'metal',col,2)
    o['dimensions']='Placeholder envelope; actual PSU including terminals and bend radius must be measured'
    for i in range(15):cube('PSU ventilation',(x-99+i*14,y-55.4,z+9),(6,1,35),'black',col,.7)
    cube('PSU inlet connector',(x+88,y-56,z-14),(25,7,17),'black',col,1)
    text_obj('PSU / DRY',(x-22,y-56.5,z-17),8,'black',col)

def feet(width,depth,col):
    for x in [-width/2+22,width/2-22]:
      for y in [-depth/2+22,depth/2-22]:cylinder('Purchased anti-vibration foot',(x,y,6),10,12,'rubber',col)

def finish(key,title,camera_pos,look_at,orthoscale):
    sc=bpy.context.scene
    studio=collection('90 STUDIO - hide for export')
    cube('Studio plinth',(0,0,-9),(2400,2000,10),'ground',studio,5)
    for name,loc,energy,size in [('Key',(-450,-600,900),36,700),('Rim',(350,250,650),32,500),('Fill',(550,-300,450),16,400)]:
        d=bpy.data.lights.new(name,'AREA');d.energy=energy;d.shape='DISK';d.size=size*MM
        o=bpy.data.objects.new(name,d);studio.objects.link(o);o.location=Vector(loc)*MM
        o.rotation_euler=(Vector(look_at)*MM-o.location).to_track_quat('-Z','Y').to_euler()
    d=bpy.data.cameras.new('Product camera');o=bpy.data.objects.new('Product camera',d);studio.objects.link(o)
    o.location=Vector(camera_pos)*MM;o.rotation_euler=(Vector(look_at)*MM-o.location).to_track_quat('-Z','Y').to_euler();d.type='ORTHO';d.ortho_scale=orthoscale*MM;sc.camera=o
    # Convenient viewport state when the file is opened.
    for screen in bpy.data.screens:
      for area in screen.areas:
       if area.type=='VIEW_3D':
        area.spaces.active.region_3d.view_distance=orthoscale*MM
        area.spaces.active.region_3d.view_location=Vector(look_at)*MM
        area.spaces.active.clip_end=100
        area.spaces.active.shading.type='MATERIAL'
    textblock=bpy.data.texts.new('READ_ME_FIRST.txt')
    textblock.write(title+'\n\n'+CFG['engineering_status']+'\n\n'+ '\n'.join(CFG['manufacturing_notes'])+'\n\nAll scene geometry is in metres. STL files exported in millimetres.\nHide purchased components to inspect printable panels.\n')
    bpy.ops.object.select_all(action='DESELECT')
    objects=[o for o in sc.objects if o.type in {'MESH','CURVE'} and studio not in o.users_collection]
    for o in objects:o.select_set(True)
    bpy.context.view_layer.objects.active=objects[0]
    blend=ROOT/(key+'.blend');bpy.ops.wm.save_as_mainfile(filepath=str(blend))
    try:bpy.ops.export_scene.gltf(filepath=str(ROOT/(key+'.glb')),export_format='GLB',use_selection=True,export_apply=True,export_cameras=False,export_lights=False)
    except Exception as e:print('GLB export',e)
    try:bpy.ops.wm.obj_export(filepath=str(ROOT/(key+'.obj')),export_selected_objects=True,apply_modifiers=True)
    except Exception as e:print('OBJ export',e)
    stldir=ROOT/'stl_fitting_prototypes'/key;stldir.mkdir(parents=True,exist_ok=True)
    part_reports=[]
    deps=bpy.context.evaluated_depsgraph_get()
    for index,part in enumerate(PRINT):
        evalo=part.evaluated_get(deps);mesh=evalo.to_mesh();mesh.calc_loop_triangles()
        verts=[evalo.matrix_world@v.co for v in mesh.vertices]
        mins=[min(v[k] for v in verts) for k in range(3)];maxs=[max(v[k] for v in verts) for k in range(3)]
        filename=f'{index+1:02d}_'+''.join(c if c.isalnum() or c in '-_' else '_' for c in part.name)+'.stl'
        # Binary STL carries local origin on the bed and actual millimetre vertex coordinates.
        with open(stldir/filename,'wb') as f:
          f.write(b'FITTING PROTOTYPE, mm, NOT VALIDATED FOR MANUFACTURING'.ljust(80,b' '));f.write(struct.pack('<I',len(mesh.loop_triangles)))
          for tri in mesh.loop_triangles:
            coords=[Vector([(verts[i][k]-mins[k])/MM for k in range(3)]) for i in tri.vertices]
            n=(coords[1]-coords[0]).cross(coords[2]-coords[0]).normalized()
            f.write(struct.pack('<12fH',*n,*coords[0],*coords[1],*coords[2],0))
        dims=[round((maxs[k]-mins[k])/MM,2) for k in range(3)]
        part_reports.append({'filename':filename,'bbox_mm':dims,'triangles':len(mesh.loop_triangles),'status':'fitting prototype'})
        evalo.to_mesh_clear()
    (stldir/'parts_manifest.json').write_text(json.dumps(part_reports,indent=2),encoding='utf-8')
    modelverts=[]
    for ob in objects:
      for v in ob.bound_box:modelverts.append(ob.matrix_world@Vector(v))
    dims=[round((max(v[k] for v in modelverts)-min(v[k] for v in modelverts))/MM,1) for k in range(3)]
    report={'model':key,'title':title,'objects':len(objects),'bbox_mm':dims,'stl_count':len(part_reports),'blend_file':str(blend),'unverified_components':sum('UNVERIFIED' in o.name for o in objects)}
    ALL_REPORTS.append(report)
    (ROOT/(key+'_validation.json')).write_text(json.dumps(report,indent=2),encoding='utf-8')
    if os.environ.get('HEATER_RENDER','1')!='0':
        sc.render.filepath=str(ROOT/(key+'_preview.png'));bpy.ops.render.render(write_still=True)
    print('COMPLETED',report,flush=True)

def immersion():
    setup('01 / AQUA - purchased tank, pump and radiator')
    shell=collection('01 PRINTED - exterior fitting prototypes');dry=collection('02 PURCHASED - dry electronics');tank=collection('03 PURCHASED - tank and dielectric fluid');boards=collection('04 PURCHASED - 3 hashboards UNVERIFIED');cool=collection('05 PURCHASED - cooling loop UNVERIFIED');controls=collection('06 CONTROLS and wiring UNVERIFIED')
    feet(460,230,dry)
    # Four sub-panels fit a common 220 mm bed; assembly joints remain for engineering.
    for x in [-172.5,-57.5,57.5,172.5]:cube('Base segment FITTING',(x,0,18),(114.7,230,12),'charcoal',shell,1.5,True)
    # PSU stays in a dry, serviceable pedestal, physically outside the liquid tank.
    psu((-110,10,58),dry)
    for yy in [-100,100]:cube('Dry pedestal side FITTING',(-110,yy,59),(228,5,70),'ivory',shell,2,True)
    for xx in [-225,5]:cube('Dry pedestal end FITTING',(xx,0,59),(5,195,70),'ivory',shell,1.5,True)
    cube('Purchased metal heat isolation tray',(-110,0,96),(224,174,3),'metal',dry,1)
    # Tank walls are separate editable purchased panels.
    for yy in [-82,82]:cube('Tank glass front or back UNVERIFIED',(-110,yy,208),(220,6,220),'glass',tank,.6)
    for xx in [-217,-3]:cube('Tank glass side UNVERIFIED',(xx,0,208),(6,158,220),'glass',tank,.6)
    cube('Tank glass bottom UNVERIFIED',(-110,0,101),(208,158,6),'glass',tank,.5)
    cube('Tank purchased lid UNVERIFIED',(-110,0,316),(220,170,5),'glass',tank,.6)
    fluid=cube('Dielectric fill 6.18L BEFORE displacement',(-110,0,198),(207,157,188),'fluid',tank,.3)
    fluid['volume_note']='Actual fill reduced by board and heatsink displacement; verify compatibility of every wetted component.'
    for x in [-180,-110,-40]:board('Z9 mini board '+str(x), (x,5,205), boards)
    for yy in [-86,86]:cube('Tank decorative lower trim',(-110,yy,104),(230,7,14),'ivory',shell,2,True)
    # Radiator is a 240-class purchased unit with two fans, shown in a front-facing vertical stack.
    cube('Radiator purchased 240 class UNVERIFIED',(160,10,174),(125,30,280),'black',cool,2)
    for z in range(44,306,5):cube('Radiator fin core',(160,-6,z),(108,3,1),'metal',cool,.1)
    for z in [109,239]:fan('Radiator 120mm fan',(160,-35,z),120,cool)
    for x in [91,229]:
      for z in [102.5,245.5]:cube('Radiator side half panel FITTING',(x,0,z),(6,110,142.5),'ivory',shell,2,True)
    for z in [32,316]:cube('Radiator end panel FITTING',(160,0,z),(144,110,6),'ivory',shell,2,True)
    for i in range(19):cube('Radiator front grille slat',(99+i*6.8,-64,174),(2,6,275),'ivory',shell,.6)
    pump=cube('Purchased pump UNVERIFIED fluid compatible',(45,-5,64),(65,65,65),'black',cool,5)
    cylinder('Pump housing front',(45,-40,65),23,9,'black',cool,'Y')
    cylinder('Pump centre',(45,-47,65),10,5,'metal',cool,'Y')
    # Coolant loop schematic geometry, not an installation routing drawing.
    tube('Hot liquid tank to radiator',[(0,22,286),(30,22,289),(64,22,292),(97,22,292)],6,'hose',cool)
    tube('Cooled liquid radiator to pump',[(98,20,57),(76,20,53),(73,-4,61)],6,'hose',cool)
    tube('Pump return to tank',[(44,-5,98),(37,-8,146),(15,-8,157),(0,-8,157)],6,'hose',cool)
    for loc in [(0,22,286),(97,22,292),(98,20,57),(0,-8,157)]:cylinder('Purchased tank bulkhead / fitting',loc,9,13,'brass',cool,'X')
    for x in [-180,-110,-40]:tube('Insulated board power wiring',[(x,4,282),(x,30,295),(x,63,302)],2,'black',controls)
    port_panel((-120,-103,52),controls)
    cylinder('Heat setting knob',(40,-107,38),14,10,'charcoal',controls,'Y')
    cylinder('Status light',(63,-108,41),2,3,'led',controls,'Y')
    text_obj('KARTON  /  AQUA',(-123,-104,77),7,'black',controls)
    finish('01_AQUA_immersion','AQUA / tank + pump + radiator',(-690,-940,620),(-5,0,156),640)

def home():
    setup('02 / HOME - premium air-cooled enclosure')
    shell=collection('01 PRINTED - exterior fitting prototypes');inside=collection('02 PURCHASED - miner and PSU UNVERIFIED');ctrl=collection('03 CONTROLS and wiring UNVERIFIED')
    feet(350,280,inside)
    # Separately named low-profile exterior panels permit editing and future segmentation.
    for x in [-87.5,87.5]:
      for y in [-70,70]:cube('Bottom quadrant FITTING',(x,y,19),(174.5,139.5,12),'charcoal',shell,3,True)
    for x in [-172.5,172.5]:
      for y in [-67.5,67.5]:
       for z in [107,273]:cube('Side panel quadrant FITTING',(x,y,z),(5,134.5,165),'charcoal',shell,2,True)
    for x in [-86.25,86.25]:
      for y in [-70,70]:cube('Top quadrant FITTING',(x,y,353),(172,139.5,10),'charcoal',shell,4,True)
    for x in [-164,164]:
      for z in [106,266]:cube('Front vertical half corner FITTING',(x,-135,z),(15,12,159.5),'charcoal',shell,5,True)
    for z in [34,341]:
      for x in [-79.25,79.25]:cube('Front horizontal half frame FITTING',(x,-135,z),(158,12,16),'charcoal',shell,5,True)
    # Slats are separate editable members, leaving a real open ventilation front.
    for i in range(27):cube('Front airflow grille slat',(-148+i*11.4,-136,185),(3.8,12,287),'charcoal',shell,1.5)
    for i in range(23):cube('Rear airflow grille slat',(-145+i*13.2,135,189),(4,8,300),'charcoal',shell,1)
    psu((0,25,64),inside)
    cube('Purchased metal isolation platform',(0,0,105),(235,190,3),'metal',inside,.4)
    # Three original-board visual envelopes, retained as separate objects.
    for x in [-65,0,65]:board('Z9 mini hashboard '+str(x),(x,24,220),inside,width=55,height=170)
    fan('Purchased large intake fan',(0,-92,226),140,inside)
    for x in [-121,121]:cube('Printed internal duct side FITTING',(x,5,228),(5,165,188),'charcoal',shell,1.5,True)
    port_panel((109,132,83),ctrl,reverse=True)
    cylinder('Heat setting knob',(119,-147,65),20,10,'charcoal',ctrl,'Y')
    cube('Knob pointer',(119,-153,76),(1.6,1.5,7),'white',ctrl,.3)
    cylinder('Status LED',(119,-148,98),2.5,3,'led',ctrl,'Y')
    text_obj('KARTON',(-92,-144,55),8,'white',ctrl)
    cube('Rear purchased mains inlet',(110,142,41),(29,12,22),'black',ctrl,1)
    finish('02_HOME_air','HOME / premium air-cooled concept',(-630,-800,510),(0,0,182),600)

def garage():
    setup('03 / GARAGE - open air-cooled service frame')
    shell=collection('01 PRINTED - fitting prototype frame');inside=collection('02 PURCHASED - donor components UNVERIFIED');ctrl=collection('03 CONTROLS and wiring UNVERIFIED')
    feet(350,230,inside)
    # Modular rails intentionally kept separate, without claiming engineered joints.
    for z in [22,226]:
      for y in [-106,106]:
       for x in [-87,87]:cube('Long frame half rail FITTING',(x,y,z),(172,12,12),'charcoal',shell,2,True)
      for x in [-168,168]:cube('End cross rail FITTING',(x,0,z),(12,205,12),'charcoal',shell,2,True)
    for x in [-168,168]:
      for y in [-106,106]:cube('Upright FITTING',(x,y,124),(12,12,196),'charcoal',shell,2,True)
    for x in [-170,170]:
      for y in [-108,108]:
       for z in [28,220]:cylinder('Frame purchased bolt',(x,y-7,z),3,4,'metal',inside,'Y',24)
    psu((30,38,63),inside)
    cube('Purchased metal board isolation tray',(20,0,101),(230,176,3),'metal',inside,.5)
    for x in [-54,10,74]:board('Z9 mini board '+str(x),(x,10,155),inside,width=54,height=95)
    fan('Large front cooling fan',(-85,-91,132),140,inside)
    for z in [65,200]:cube('Front fan guard FITTING',(-85,-108,z),(146,7,5),'charcoal',shell,2,True)
    for angle in [0,math.pi/4,-math.pi/4]:
      bar=cube('Fan protection crossbar FITTING',(-85,-109,132),(144,5,5),'charcoal',shell,2,True);bar.rotation_euler[1]=angle
    for x in [-54,10,74]:tube('Power and data cable visual',[(x,13,205),(x,30,219),(117,45,208)],2,'black',ctrl)
    cube('Controller cover FITTING',(122,1,185),(64,116,59),'charcoal',shell,3,True)
    for i in range(7):cube('Controller ventilation indication',(98+i*8,-59,185),(2,1,33),'black',ctrl,.4)
    port_panel((116,-65,179),ctrl)
    cylinder('WiFi antenna visual',(142,24,229),4,57,'black',ctrl,'Z')
    cube('Service latch FITTING',(153,-55,178),(10,10,27),'orange',shell,2,True)
    text_obj('KARTON / GARAGE',(67,-113,35),7,'white',ctrl)
    finish('03_GARAGE_air','GARAGE / open air-cooled service frame',(-650,-850,480),(0,0,124),590)

if __name__=='__main__':
    only=os.environ.get('HEATER_ONLY','')
    for key,fn in [('01',immersion),('02',home),('03',garage)]:
        if not only or only==key:fn()
    (ROOT/'model_validation_summary.json').write_text(json.dumps(ALL_REPORTS,indent=2),encoding='utf-8')
    print('ALL FINISHED',flush=True)
