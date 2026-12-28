"""
3D 人体骨骼生成器（COCO/DWPose 18 点）——离线预设生成与自审专用
坐标约定：+X 画面右（正面角色的左肩在 +X，右肩在 -X），+Y 世界向上（地面 y=0），+Z 朝向镜头
"""
import math

L_SPINE = 0.255
HALF_SH  = 0.096
HALF_HIP = 0.084
L_UARM   = 0.158
L_FARM   = 0.138
L_THIGH  = 0.218
L_SHIN   = 0.210

JOINT_NAMES = ['nose','neck','r_shoulder','r_elbow','r_wrist','l_shoulder','l_elbow','l_wrist',
               'r_hip','r_knee','r_ankle','l_hip','l_knee','l_ankle','r_eye','l_eye','r_ear','l_ear']
LIMBS = [[1,2],[1,5],[2,3],[3,4],[5,6],[6,7],[1,8],[8,9],[9,10],[1,11],[11,12],[12,13],[1,0],[0,14],[14,16],[0,15],[15,17]]

def vadd(a, b): return [a[0]+b[0], a[1]+b[1], a[2]+b[2]]
def vsub(a, b): return [a[0]-b[0], a[1]-b[1], a[2]-b[2]]
def vmul(a, s): return [a[0]*s, a[1]*s, a[2]*s]
def vdot(a, b): return a[0]*b[0]+a[1]*b[1]+a[2]*b[2]
def vcross(a, b): return [a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0]]
def vlen(a): return math.sqrt(vdot(a, a))
def vnorm(a):
    l = vlen(a)
    return [a[0]/l, a[1]/l, a[2]/l] if l > 1e-9 else [0.0, 1.0, 0.0]

def rot(v, axis, deg):
    k = vnorm(axis)
    th = math.radians(deg)
    c, s = math.cos(th), math.sin(th)
    ck = vcross(k, v)
    dk = vdot(k, v)
    return [v[i]*c + ck[i]*s + k[i]*dk*(1.0 - c) for i in range(3)]

def two_bone(root, target, l1, l2, pole):
    dvec = vsub(target, root)
    d = vlen(dvec)
    dc = max(abs(l1 - l2) + 0.015, min(l1 + l2 - 0.004, d))
    dir_ac = vnorm(dvec)
    end = vadd(root, vmul(dir_ac, dc))
    cos_a = max(-1.0, min(1.0, (l1*l1 + dc*dc - l2*l2) / (2*l1*dc)))
    sin_a = math.sqrt(max(0.0, 1.0 - cos_a*cos_a))
    pole_p = vsub(pole, vmul(dir_ac, vdot(pole, dir_ac)))
    if vlen(pole_p) < 1e-6:
        pole_p = [1, 0, 0] if abs(dir_ac[0]) < 0.9 else [0, 0, 1]
    pole_u = vnorm(pole_p)
    mid = vadd(vadd(root, vmul(dir_ac, l1*cos_a)), vmul(pole_u, l1*sin_a))
    return mid, end

def make_pose(
    pelvis=(0.0, 0.475, 0.0),
    torso_yaw=0.0, spine_lean=0.0, spine_tilt=0.0,
    head_yaw=0.0, head_pitch=0.0,   # head_pitch: 相对脊柱附加抬头角（躺姿设 -spine_lean 即脸朝天）
    lwrist=None, rwrist=None, lankle=None, rankle=None,
    lelbow_pole=None, relbow_pole=None, lknee_pole=None, rknee_pole=None,
    ground_ankles=True,
):
    pelvis = list(pelvis)
    yaw_r = math.radians(torso_yaw)
    L_raw = [math.cos(yaw_r), 0.0, -math.sin(yaw_r)]
    F_horiz = [math.sin(yaw_r), 0.0, math.cos(yaw_r)]

    # 脊柱：先左右侧倾（绕水平前后轴），再前后倾（绕局部左轴）
    U_sp = vnorm(rot([0.0, 1.0, 0.0], [0, 0, 1], -spine_tilt))
    L_tmp = vnorm(vsub(L_raw, vmul(U_sp, vdot(L_raw, U_sp))))
    U_sp = vnorm(rot(U_sp, L_tmp, spine_lean))
    L = vnorm(vsub(L_raw, vmul(U_sp, vdot(L_raw, U_sp))))
    F_sp = vnorm(vcross(L, U_sp))
    if vdot(F_sp, F_horiz) < 0 and abs(spine_lean) < 80:
        # 极小概率方向翻转保护
        pass

    neck = vadd(pelvis, vmul(U_sp, L_SPINE))
    r_sh = vadd(neck, vmul(L, -HALF_SH))
    l_sh = vadd(neck, vmul(L, HALF_SH))
    r_hip = vadd(pelvis, vmul(L, -HALF_HIP))
    l_hip = vadd(pelvis, vmul(L, HALF_HIP))

    # 头部局部朝向：沿脊柱方向为基准再按 head_pitch 调整
    pitch_head = spine_lean + head_pitch
    U_h = vnorm(rot([0.0, 1.0, 0.0], L, pitch_head))
    # 确保 L 与 U_h 垂直
    L_h = vnorm(vsub(L, vmul(U_h, vdot(L, U_h))))
    F_h = vnorm(vcross(L_h, U_h))

    nose  = vadd(vadd(neck, vmul(U_h, 0.080)), vmul(F_h, 0.016))
    r_eye = vadd(vadd(neck, vmul(U_h, 0.106)), vadd(vmul(L_h, -0.034), vmul(F_h, 0.010)))
    l_eye = vadd(vadd(neck, vmul(U_h, 0.106)), vadd(vmul(L_h, 0.034), vmul(F_h, 0.010)))
    r_ear = vadd(vadd(neck, vmul(U_h, 0.088)), vadd(vmul(L_h, -0.062), vmul(F_h, 0.0)))
    l_ear = vadd(vadd(neck, vmul(U_h, 0.088)), vadd(vmul(L_h, 0.062), vmul(F_h, 0.0)))

    ctx = {'pelvis': pelvis, 'neck': neck, 'U': U_sp, 'F': F_sp, 'L': L,
           'r_sh': r_sh, 'l_sh': l_sh, 'r_hip': r_hip, 'l_hip': l_hip}

    def resolve(v, default_pt):
        if v is None: return default_pt
        return v(ctx) if callable(v) else list(v)

    # 默认手腕自然垂在大腿侧
    rw_def = vadd(r_hip, vadd(vmul(U_sp, -L_THIGH*0.85), vadd(vmul(L, -0.04), vmul(F_sp, 0.04))))
    lw_def = vadd(l_hip, vadd(vmul(U_sp, -L_THIGH*0.85), vadd(vmul(L, 0.04), vmul(F_sp, 0.04))))
    rw_t = resolve(rwrist, rw_def)
    lw_t = resolve(lwrist, lw_def)
    # 默认肘极向：向后微外展
    r_ep_def = vadd(vmul(F_sp, -1.0), vmul(L, -0.35))
    l_ep_def = vadd(vmul(F_sp, -1.0), vmul(L, 0.35))
    r_el, rw = two_bone(r_sh, rw_t, L_UARM, L_FARM, resolve(relbow_pole, r_ep_def))
    l_el, lw = two_bone(l_sh, lw_t, L_UARM, L_FARM, resolve(lelbow_pole, l_ep_def))

    # 脚踝目标：站姿踩地，非站姿（躺）沿身体前方伸展
    if ground_ankles:
        la_def = [pelvis[0] + L[0]*0.06, 0.04, pelvis[2] + L[2]*0.06]
        ra_def = [pelvis[0] - L[0]*0.06, 0.04, pelvis[2] - L[2]*0.06]
    else:
        la_def = vadd(pelvis, vadd(vmul(F_sp, 0.41), vmul(L, 0.07)))
        ra_def = vadd(pelvis, vadd(vmul(F_sp, 0.41), vmul(L, -0.07)))
    la_t = resolve(lankle, la_def)
    ra_t = resolve(rankle, ra_def)
    kp_def = F_sp
    r_kn, r_ank = two_bone(r_hip, ra_t, L_THIGH, L_SHIN, resolve(rknee_pole, kp_def))
    l_kn, l_ank = two_bone(l_hip, la_t, L_THIGH, L_SHIN, resolve(lknee_pole, kp_def))

    return [
        nose, neck, r_sh, r_el, rw, l_sh, l_el, lw,
        r_hip, r_kn, r_ank, l_hip, l_kn, l_ank,
        r_eye, l_eye, r_ear, l_ear
    ]

def transform_b3d(pts, dx=0.0, dz=0.0, scale=1.0, yaw=0.0, ground_y=0.0):
    """绕骨盆竖直轴旋转 yaw，按 ground_y 缩放高度比例，再把骨盆平移到 (pelvis.x+dx, 原骨盆y*scale 相对 ground_y, pelvis.z+dz)"""
    pelvis = vmul(vadd(pts[8], pts[11]), 0.5)
    gy_new = ground_y + (pelvis[1] - ground_y) * scale
    out = []
    for p in pts:
        rel = [p[0] - pelvis[0], (p[1] - ground_y) * scale, p[2] - pelvis[2]]
        rel = rot(rel, [0, 1, 0], -yaw)
        out.append([
            round(rel[0] + pelvis[0] + dx, 4),
            round(rel[1] + ground_y, 4),
            round(rel[2] + pelvis[2] + dz, 4),
        ])
    return out

def project_pose(pts3d, cam=None):
    """与前端 JS 完全一致的透视投影：cy 是 focusY 参考高度点的屏幕 y；pitch 正=俯视(头近大)、负=仰拍(腿近大)"""
    c = {'yaw': 0.0, 'pitch': 0.0, 'zoom': 0.92, 'cx': 0.5, 'cy': 0.53, 'D': 2.4, 'focusY': 0.42}
    if cam: c.update(cam)
    fy = c['focusY']
    out = []
    for p in pts3d:
        q = [p[0], p[1] - fy, p[2]]
        q = rot(q, [0, 1, 0], -c['yaw'])
        q = rot(q, [1, 0, 0], c['pitch'])
        depth = max(0.6, c['D'] - q[2])
        s = c['D'] / depth
        px = c['cx'] + q[0] * c['zoom'] * s
        py = c['cy'] - q[1] * c['zoom'] * s
        out.append([round(px, 4), round(py, 4), 1, round(s, 3)])
    return out

def lay_on_bed(pts, head_dir=1.0, floor_y=0.08):
    """把站立模型放倒成脸朝天花板（+Y）、沿世界 X 轴横躺的姿态，并贴到 floor_y 高度"""
    pelvis = vmul(vadd(pts[8], pts[11]), 0.5)
    tmp = []
    for p in pts:
        q = [p[0]-pelvis[0], p[1]-pelvis[1], p[2]-pelvis[2]]
        q = rot(q, [1, 0, 0], -90.0)  # 向后放倒平躺，脸朝 +Y
        q = rot(q, [0, 1, 0], -90.0 * head_dir)  # 身体轴线转到 X 轴
        tmp.append(q)
    min_y = min(p[1] for p in tmp)
    min_x = (max(p[0] for p in tmp) + min(p[0] for p in tmp)) * 0.5
    return [[round(p[0]-min_x, 4), round(p[1]-min_y+floor_y, 4), round(p[2], 4)] for p in tmp]
