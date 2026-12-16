"""Build user's printed-frame/acrylic-window immersion revision.

Requires the accepted 01_AQUA_immersion.blend and build_blender_models.py
alongside this script. Original three scenes are not modified.
This is a sealing/layout prototype, not a validated liquid container.
"""
import bpy, sys, math
from pathlib import Path

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
import build_blender_models as b

bpy.ops.wm.open_mainfile(filepath=str(ROOT/'01_AQUA_immersion.blend'))
for col in list(bpy.data.collections):
    if col.name.startswith('90 STUDIO'):
        for ob in list(col.objects):bpy.data.objects.remove(ob,do_unlink=True)
        bpy.data.collections.remove(col)

names={
 'charcoal':'ASA - graphite concept','ivory':'ASA - warm ivory concept',
 'orange':'ASA - burnt orange accent','black':'Purchased black anodised metal',
 'metal':'Purchased aluminium','brass':'Purchased brass fittings',
 'pcb':'UNVERIFIED PCB visual','gold':'Connector contacts',
 'glass':'Purchased clear tank - compatibility pending',
 'fluid':'Dielectric fluid - illustrative fill only',
 'hose':'Purchased hose - compatibility pending',
 'rubber':'Purchased silicone / rubber feet','white':'Printed labels',
 'led':'Status light','ground':'Studio surface'
}
b.M={k:bpy.data.materials[v] for k,v in names.items()}
b.PRINT=[];b.ALL_REPORTS=[]
frame=b.collection('07 PRINTED WINDOW REVISION - sealing UNVERIFIED')
seals=b.collection('08 PURCHASED acrylic windows gaskets bolts UNVERIFIED')
sbc=b.collection('09 OPTIONAL local controller - firmware UNVERIFIED')

# Convert two side walls and the bottom to opaque prototype plastic.
for o in list(bpy.data.objects):
    if o.name.startswith('Tank glass side'):
        o.name='Printed liquid-wall concept UNVERIFIED'
        o.data.materials.clear();o.data.materials.append(b.M['charcoal'])
        o['status']='FDM liquid-tightness and dielectric compatibility NOT validated'
    elif o.name.startswith('Tank glass bottom'):
        o.name='Printed opaque vessel bottom UNVERIFIED'
        o.data.materials.clear();o.data.materials.append(b.M['charcoal'])
        o['status']='Concept bottom; structural loads, seal and liquid-tightness unverified'
    elif o.name.startswith('Tank glass front or back'):
        o.name='Purchased acrylic window in groove UNVERIFIED'
        o.dimensions=(.198,.004,.196)
        o.location.z=.208
        o['status']='Purchased acrylic window. Material, seal, groove and clamping geometry unverified.'
    elif o.name.startswith('Tank purchased lid'):
        o.name='Printed removable lid UNVERIFIED'
        o.data.materials.clear();o.data.materials.append(b.M['ivory'])

# Concept corner frame with distinct seal/groove/bezel objects.
for x in [-218,-2]:
  for y in [-80,80]:
    ob=b.cube('Printed corner post UNVERIFIED',(x,y,208),(12,12,222),'charcoal',frame,2)
    ob['status']='Fit prototype only; no structural or sealing approval'
for y in [-85,85]:
    # Rubber rectangle follows the compression perimeter; separate editable members.
    for x in [-210,-10]:
        b.cube('Purchased gasket vertical UNVERIFIED',(x,y,208),(4,3,202),'rubber',seals,.8)
    for z in [108,308]:
        b.cube('Purchased gasket horizontal UNVERIFIED',(-110,y,z),(204,3,4),'rubber',seals,.8)
    # Opaque bezel covers the glass edge and presses on the gasket.
    for x in [-215,-5]:
        ob=b.cube('Printed compression bezel upright UNVERIFIED',(x,y*1.065,208),(12,7,216),'ivory',frame,1.5)
        ob['status']='Groove, screw preload and seal compression must be engineered'
    for z in [103,313]:
        b.cube('Printed compression bezel crossbar UNVERIFIED',(-110,y*1.065,z),(220,7,12),'ivory',frame,1.5)
    outward=-1 if y<0 else 1
    # Purchased through-bolts shown on the flange, avoiding the clear window area.
    for x in [-215,-5]:
      for z in [108,158,208,258,308]:
        b.cylinder('Purchased bezel bolt UNVERIFIED',(x,y*1.065+outward*4.5,z),2.6,3,'metal',seals,'Y',24)
    for x in [-165,-110,-55]:
      for z in [103,313]:
        b.cylinder('Purchased bezel bolt UNVERIFIED',(x,y*1.065+outward*4.5,z),2.6,3,'metal',seals,'Y',24)

# Optional low-power SBC in dry front bay: separate from ASIC controller.
pcb=b.cube('Offline_controller_UNVERIFIED PCB',(-117,-77,67),(65,30,1.6),'pcb',sbc,.4)
pcb['function']='Optional local user interface and temperature supervision; offline ASIC hashing requires separate firmware validation'
pcb['status']='Board envelope only; not a selected supplier model and not connected firmware'
b.cube('Offline controller CPU UNVERIFIED',(-117,-77,71),(12,12,4),'black',sbc,.4)
for i in range(16):b.cube('SBC GPIO placeholder',(-144+i*3.5,-65,70),(1,1,5),'gold',sbc,.1)
b.cube('Offline controller USB power UNVERIFIED',(-88,-77,70),(9,8,5),'metal',sbc,.4)
b.tube('SBC to miner controller connection UNVERIFIED',[(-117,-76,75),(-79,-76,84),(-40,-65,82)],1.7,'black',sbc)
for ob in sbc.objects:ob['engineering_status']='Optional concept controller. Does not replace native ASIC controller.'

for o in bpy.data.objects:
    if o.type=='FONT' and o.data.body=='KARTON  /  AQUA':o.data.body='KARTON / AQUA V2'
notes=bpy.data.texts.new('AQUA_V2_READ_FIRST.txt')
notes.write('PRINTED FRAME + ACRYLIC WINDOWS CONCEPT\n\n'
 'User requested revision: opaque printed sides and bottom, transparent purchased windows, separate compression bezels and seals.\n'
 'Liquid-tightness of FDM, material compatibility, screw loads, seal compression, groove detail and thermal expansion are NOT validated.\n'
 'These objects are assembly-layout geometry, not ready-to-print pressure-vessel drawings. No new STL files provided.\n'
 'Offline_controller_UNVERIFIED is a separate optional small-board-computer envelope in the dry bay.\n'
 'Local ASIC operation without Internet and safety shutdown behaviour require hardware/firmware experiments. No working control software is included.\n')
bpy.context.scene['engineering_status']='Printed enclosure/window seal layout prototype. Not a validated vessel. Offline controller behaviour unverified.'
b.finish('01b_AQUA_printed_window_concept','AQUA V2 / printed frame + purchased acrylic windows',(-690,-940,620),(-5,0,156),650)
print('PRINTED WINDOW REVISION FINISHED',flush=True)
