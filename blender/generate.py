import bpy, sys, math, os, subprocess

argv = sys.argv[sys.argv.index("--")+1:] if "--" in sys.argv else []
args = {argv[i]:argv[i+1] for i in range(0, len(argv)-1, 2)}
TEXT = args.get("--text", "DARKSERVER")
AUDIO = args.get("--audio", None)
OUT = args.get("--out", "out.mp4")
DUR = 10

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.object.text_add(location=(0,0,0))
txt = bpy.context.object
txt.data.body = TEXT
txt.data.size = 1.2
txt.data.extrude = 0.08
txt.rotation_euler = (math.radians(90), 0, 0)

bpy.ops.mesh.primitive_uv_sphere_add(radius=0.5, location=(3, 2, -2))
sphere = bpy.context.object
bpy.ops.object.camera_add(location=(0, -6, 0), rotation=(math.radians(90), 0, 0))
bpy.context.scene.camera = bpy.context.object
bpy.ops.object.light_add(type='AREA', location=(5, -3, 5))
bpy.context.object.data.energy = 200

scene = bpy.context.scene
scene.frame_start = 1; scene.frame_end = DUR * 24
sphere.rotation_euler = (0,0,0); sphere.keyframe_insert("rotation_euler", frame=1)
sphere.rotation_euler = (0, math.radians(360), 0); sphere.keyframe_insert("rotation_euler", frame=DUR*24)

scene.render.engine = 'BLENDER_WORKBENCH'
scene.render.resolution_x = 1280; scene.render.resolution_y = 720; scene.render.fps = 24
scene.render.image_settings.file_format = 'FFMPEG'
scene.render.ffmpeg.format = 'MPEG4'; scene.render.ffmpeg.codec = 'H264'
scene.render.filepath = OUT
bpy.ops.render.render(animation=True)

if AUDIO and os.path.exists(AUDIO):
    tmp = OUT + ".muxed.mp4"
    subprocess.run(["ffmpeg","-y","-i",OUT,"-i",AUDIO,"-c:v","copy","-c:a","aac","-shortest", tmp], check=True)
    os.replace(tmp, OUT)
