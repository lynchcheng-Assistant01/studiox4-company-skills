"""Read-only SKP comparison. Match same-lineage instance paths, not just top-level boxes."""
import argparse
import ctypes as C
import hashlib
import json
import math
from pathlib import Path
import sys
from skp_inspect import API, Ref, Ptr, Size, by, framework
from skp_panels import Matrix, Point, compose, transform, IDENTITY


def digest(obj):
    return hashlib.sha256(json.dumps(obj, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def point_mm(p):
    out=tuple(round(float(x)*25.4,4) or 0. for x in p)
    if not all(map(math.isfinite,out)):
        raise ValueError("Invalid coordinates")
    return out


def ring(pts):
    if len(pts)<3:
        raise ValueError("Incomplete loop")
    low=min(pts)
    return min(pts[j:]+pts[:j] for j,p in enumerate(pts) if p==low)


def describe(surface,matrix,store_faces=False):
    # Cache each transformed vertex. Face order and the first edge of a loop can change on save.
    coords={}
    def v(p):
        if p not in coords:
            coords[p]=point_mm(transform(matrix,p))
        return coords[p]
    faces,marks=[],[]
    for loops,appearance in surface:
        outer=ring(tuple(v(p) for p in loops[0]))
        cuts=tuple(sorted(ring(tuple(v(p) for p in h)) for h in loops[1:]))
        faces.append((outer,cuts))
        marks.append((outer,cuts,appearance))
    vertices=set(coords.values())
    result=dict(faces=len(faces),points=len(vertices),holes=sum(len(h)for _,h in faces),
                face_geometry=digest(sorted(faces)),face_properties=digest(sorted(marks)),
                bounds=[list(map(fn,zip(*vertices))) for fn in (min,max)] if vertices else None)


    if store_faces:
        # Retain identities only during comparison. Do not print a huge copy of the model.
        result["_styles"]={face:style for face,style in zip(faces,(item[1]for item in surface))}
    return result


def segments(edges,matrix):
    # Endpoints are unordered. Preserve each segment and its multiplicity, including coincident lines.
    output=[]
    for a,b,props in edges:
        pair=tuple(sorted(point_mm(transform(matrix,v))for v in (a,b)))
        output.append((pair,props))
    return sorted(output)


def linear_changes(before,after):
    left,right=before.get('_lines',()),after.get('_lines',())
    group=[]
    for seq in (left,right):
        d={}
        for key,value in seq:d.setdefault(key,[]).append(value)
        group.append(d)
    a,b=group
    geometry=([k for k,v in left]!=[k for k,v in right])
    style=any(a[k]!=b[k]for k in a.keys()&b.keys())
    return geometry,style


def index(records):
    rows={}
    for row in records:
        path=tuple(row['path'])
        if path in rows or any(type(pid)is not int or pid<=0 for pid in path):
            raise ValueError("No unique stable instance path")
        rows[path]=row
    return rows


def compare(old,new):
    a,b=map(index,(old,new))
    delta={"added":[], "removed":[], "shape":[], "moved":[], "appearance":[], "binding":[], "role_change":[], "linework":[]}
    def emit(category,path):
        before,after=a.get(path),b.get(path)
        rep=after or before
        entry=dict(path=list(path),name=rep.get("name",""),tag=rep.get("tag",""))
        if category in ("shape","role_change"):
            entry.update(points=[before["points"],after["points"]],faces=[before["faces"],after["faces"]],
                         holes=[before["holes"],after["holes"]],same_bounds=before["bounds"]==after["bounds"],world_surface_changed=before['face_geometry']!=after['face_geometry'])
        if category=="linework":
            entry.update(count=[before["edge_count"],after["edge_count"]],
                         world_changed=before["edge_geometry"]!=after["edge_geometry"])
        delta[category].append(entry)
    for path in sorted(a.keys()|b.keys()):
        if path not in a:emit("added",path);continue
        if path not in b:emit("removed",path);continue
        left,right=a[path],b[path]
        if left["local_geometry"]!=right["local_geometry"]:emit("shape",path)
        if bool(left["faces"])!=bool(right["faces"]) or bool(left["children"])!=bool(right["children"]):
            emit("role_change",path)
        if left["world_axes"]!=right["world_axes"] or (left["local_geometry"]==right["local_geometry"]
                and left["face_geometry"]!=right["face_geometry"]):emit("moved",path)
        a0=left.get("_styles",{});b0=right.get("_styles",{})
        shared_change=any(a0[k]!=b0[k]for k in a0.keys() & b0.keys())
        line_change,line_style=linear_changes(left,right)
        if line_change:emit("linework",path)
        if line_style or shared_change or left["instance_appearance"]!=right["instance_appearance"] or (
           left["local_geometry"]==right["local_geometry"] and left["local_appearance"]!=right["local_appearance"]):
            emit("appearance",path)
        if (left["definition"],left["name"])!=(right["definition"],right["name"]):emit("binding",path)
    delta["counts"]={key:len(items)for key,items in delta.items()}
    return delta


class Reader(API):
    def material(self,op,obj):
        ref=Ref()
        rc=self.bind(op,[Ref,Ptr(Ref)])(obj,by(ref))
        if rc==9:return ""
        if rc or not ref.ptr:raise RuntimeError("Unreadable material")
        if ref.ptr not in self.materials:self.materials[ref.ptr]=self.name("Material",ref)
        return self.materials[ref.ptr]

    def attributes(self,draw):
        layer=self.get('DrawingElementGetLayer',draw)
        if layer.ptr not in self.tags:
            self.tags[layer.ptr]=(self.name("Layer",layer),self.get("LayerGetVisibility",layer,C.c_bool))
        return (*self.tags[layer.ptr],self.get("DrawingElementGetHidden",draw,C.c_bool))

    def loose(self,container):
        n=Size()
        self.call("EntitiesGetNumEdges",[Ref,C.c_bool,Ptr(Size)],container,True,by(n))
        if not n.value:return []
        edges,got=(Ref*n.value)(),Size()
        self.call("EntitiesGetEdges",[Ref,C.c_bool,Size,Ptr(Ref),Ptr(Size)],container,True,n.value,edges,by(got))
        if got.value!=n.value:raise ValueError("Incomplete edge inventory")
        out=[]
        for e in edges:
            a,b=[self.get("VertexGetPosition",self.get("EdgeGet"+s+"Vertex",e),Point)for s in ("Start","End")]
            draw=self.bind("EdgeToDrawingElement",[Ref],Ref)(e)
            props=self.attributes(draw)+(self.material("DrawingElementGetMaterial",draw),)
            out.append((tuple(a.data),tuple(b.data),props))
        return out

    def surface(self,container):
        faces=[]
        cache={}
        def vertices(loop):
            result=[]
            for v in self.members("Loop",loop,"Vertices"):
                if v.ptr not in cache:cache[v.ptr]=tuple(self.get("VertexGetPosition",v,Point).data)
                result.append(cache[v.ptr])
            return result
        for f in self.members("Entities",container,"Faces"):
            loops=[vertices(self.get("FaceGetOuterLoop",f))]
            loops.extend(vertices(h)for h in self.members("Face",f,"InnerLoops"))
            draw=self.bind("FaceToDrawingElement",[Ref],Ref)(f)
            fields=self.attributes(draw)+(self.material("FaceGetFrontMaterial",f),self.material("FaceGetBackMaterial",f))
            faces.append((loops,fields))
        return faces

    def inventory(self,model):
        self.tags={};self.materials={};cache={};items=[]
        root=self.get("ModelGetEntities",model)
        def visit(container,path,m,trail,props):
            if container.ptr in trail or len(path)>256:raise ValueError("Cyclic or excessively deep hierarchy")
            if container.ptr not in cache:
                surface=self.surface(container)
                lines=self.loose(container)
                cache[container.ptr]=(surface,describe(surface,IDENTITY,True),lines,segments(lines,IDENTITY))
            surface,local,lines,local_lines=cache[container.ptr]
            world=describe(surface,m)
            path_edges=[k for k,v in segments(lines,m)]
            world.update(edge_count=len(path_edges),edge_geometry=digest(path_edges),_lines=local_lines)
            if getattr(self,"expose_lines",False):world["edges_mm"]=path_edges
            axes=[point_mm(transform(m,point)) for point in [(0,0,0),(1,0,0),(0,1,0),(0,0,1)]]
            world.update(path=path,world_axes=axes,local_geometry=local['face_geometry'],
                         local_appearance=local['face_properties'],_styles=local['_styles'],**props)
            world["children"]=0
            items.append(world)
            for typ,collection in [('Group','Groups'),('ComponentInstance','Instances')]:
                for obj in self.members("Entities",container,collection):
                    world["children"]+=1
                    entity=self.bind(typ+"ToEntity",[Ref],Ref)(obj)
                    draw=self.bind(typ+"ToDrawingElement",[Ref],Ref)(obj)
                    definition=self.get(typ+"GetDefinition",obj)
                    child=self.get("ComponentDefinitionGetEntities",definition)
                    de=self.bind("ComponentDefinitionToEntity",[Ref],Ref)(definition)
                    pid=self.get("EntityGetPersistentID",entity,C.c_int64)
                    did=self.get("EntityGetPersistentID",de,C.c_int64)
                    transform0=tuple(self.get(typ+"GetTransform",obj,Matrix).data)
                    tag,visible,hidden=self.attributes(draw)
                    visit(child,path+[pid],compose(m,transform0),trail+(container.ptr,),
                        dict(name=self.name(typ,obj),tag=tag,definition=did,
                             instance_appearance=(tag,visible,hidden,self.material("DrawingElementGetMaterial",draw))))
        visit(root,[],IDENTITY,(),dict(name="",tag="",definition=None,instance_appearance=None))
        index(items)
        return dict(items=items,instances=len(items)-1,face_sets=sum(bool(row['faces'])for row in items))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('model',type=Path)
    p.add_argument('--baseline',type=Path,help='Earlier save of this same model only')
    p.add_argument('--all',action='store_true',help='Include every instance record')
    p.add_argument('--lines',action='store_true',help='Include all instance records and loose edge endpoints in world mm')
    p.add_argument('--api',type=Path)
    args=p.parse_args()
    api=Reader(framework(args.api));api.expose_lines=args.lines
    api.bind('Initialize',[],None)()
    try:
        now=api.reopen(args.model)
        if args.baseline:
            old=api.reopen(args.baseline)
            now.update(baseline_sha256=old['sha256'],changes=compare(old['items'],now['items']))
            if not (args.all or args.lines):del now['items']
    finally:
        api.bind('Terminate',[],None)()
    for row in now.get('items',[]):
        for key in ('_styles','_lines'):row.pop(key,None)
    now['scope']=("Candidates on full instance paths, including hidden geometry. Local face boundaries and orientation, "
                  "definition IDs, world placement and named materials. Shape changes may include re-tessellation. "
                  "Standalone segments use unordered endpoints. No curve semantics, guides, face-edge styles, UV maps, same-name material edits, dynamic fields or scene overrides. "
                  "Coordinates rounded in mm. Check candidate locations and final views independently.")
    print(json.dumps(now,ensure_ascii=False,allow_nan=False,indent=1))


if __name__=="__main__":
    try:main()
    except (ValueError,RuntimeError,AttributeError,OSError,ArithmeticError)as exc:
        print("Cannot confirm instance changes:",exc,file=sys.stderr)
        sys.exit(2)
