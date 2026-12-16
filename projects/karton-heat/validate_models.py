"""Geometry and reopen checks. Run with Blender or Python containing bpy."""
import bpy, json, struct, math
from pathlib import Path
from collections import Counter

ROOT=Path(__file__).resolve().parent
reports=[]
for name in ['01_AQUA_immersion','02_HOME_air','03_GARAGE_air']:
    bpy.ops.wm.open_mainfile(filepath=str(ROOT/(name+'.blend')))
    scene=bpy.context.scene
    assert scene.render.engine=='CYCLES'
    assert scene.camera is not None
    board_count=sum('PCB UNVERIFIED' in o.name for o in scene.objects)
    assert board_count==3,(name,board_count)
    native_objects=len(scene.objects)
    d=ROOT/'stl_fitting_prototypes'/name
    manifest=json.loads((d/'parts_manifest.json').read_text())
    expected={r['filename'] for r in manifest}
    # Remove stale export revisions: manifest is the definitive selection.
    for path in d.glob('*.stl'):
        if path.name not in expected:path.unlink()
    part_results=[]
    for row in manifest:
        path=d/row['filename'];raw=path.read_bytes();count=struct.unpack_from('<I',raw,80)[0]
        assert len(raw)==84+count*50
        edges=Counter();vertices=[];signedvol=0;degenerate=0
        for i in range(count):
            values=struct.unpack_from('<12fH',raw,84+50*i)
            a,b,c=[tuple(round(v,5) for v in values[k:k+3]) for k in [3,6,9]]
            vertices.extend([a,b,c])
            for u,v in [(a,b),(b,c),(c,a)]:edges[tuple(sorted([u,v]))]+=1
            ax,ay,az=a;bx,by,bz=b;cx,cy,cz=c
            signedvol+=(ax*(by*cz-bz*cy)-ay*(bx*cz-bz*cx)+az*(bx*cy-by*cx))/6
            ab=[b[k]-a[k] for k in range(3)];ac=[c[k]-a[k] for k in range(3)]
            cross=[ab[1]*ac[2]-ab[2]*ac[1],ab[2]*ac[0]-ab[0]*ac[2],ab[0]*ac[1]-ab[1]*ac[0]]
            if sum(x*x for x in cross)<1e-16:degenerate+=1
        bad=sum(v!=2 for v in edges.values())
        assert bad==0,(name,path.name,bad)
        dims=[round(max(v[k] for v in vertices)-min(v[k] for v in vertices),3) for k in range(3)]
        assert max(dims)<=256.01,(name,path.name,dims)
        part_results.append({'file':path.name,'triangles':count,'bbox_mm':dims,'non_manifold_edges':bad,'degenerate_triangles':degenerate,'solid_volume_cm3':round(abs(signedvol)/1000,3),'fits_256mm_cube':True})
    summary=json.loads((ROOT/(name+'_validation.json')).read_text())
    summary.update({'blender_version':bpy.app.version_string,'native_reopen':'PASS','native_object_count':native_objects,'hashboard_count':board_count,'stl_parts_checked':len(part_results),'all_stl_watertight_by_edge_count':True,'all_selected_stl_parts_within_256mm':True,'engineering_validation':'NOT PERFORMED; fitting concepts only','stl_details':part_results})
    # Independently re-import the interchange model.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(ROOT/(name+'.glb')))
    summary['glb_import']='PASS';summary['glb_import_objects']=len(bpy.context.scene.objects)
    reports.append(summary)
(ROOT/'validation_report.json').write_text(json.dumps(reports,indent=2),encoding='utf-8')
(ROOT/'model_validation_summary.json').write_text(json.dumps([{k:v for k,v in r.items() if k!='stl_details'} for r in reports],indent=2),encoding='utf-8')
print(json.dumps([{k:v for k,v in r.items() if k!='stl_details'} for r in reports],indent=2))
