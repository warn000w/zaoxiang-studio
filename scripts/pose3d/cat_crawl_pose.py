import sys, json, math, urllib.request, base64
from pathlib import Path
sys.path.insert(0, r"D:\ZaoXiang\scripts\pose3d")
import sk3d_engine as E

L_UARM, L_FARM, L_THIGH, L_SHIN, L_SPINE = E.L_UARM, E.L_FARM, E.L_THIGH, E.L_SHIN, E.L_SPINE

# 人物面朝 -Z（爬向远处），背朝 +Z（朝向镜头）。
# 背影视角左右：左肢(index 5/6/7/11/12/13) 在画面左侧 = -X；右肢(index 2/3/4/8/9/10) 在 +X。
pelvis = [0.0, 0.26, 0.10]
dy_sp = 0.21 - pelvis[1]   # -0.05 塌腰
dz_sp = -math.sqrt(L_SPINE**2 - dy_sp**2)  # 向前(-Z) 0.25m
neck = [0.0, 0.21, pelvis[2] + dz_sp]     # neck ≈ (0, 0.21, -0.15)

l_hip = [-0.054, 0.252, 0.10]
r_hip = [0.054, 0.252, 0.10]
# 膝盖贴地 y=0.05，位于髋前下方，距离严格校准为 L_THIGH
kn_l_raw, kn_r_raw = [-0.11, 0.05, 0.04], [0.11, 0.05, 0.04]
# 沿髋到期望膝方向取精确 L_THIGH 作为膝位置
kn_l = E.vadd(l_hip, E.vmul(E.vnorm(E.vsub(kn_l_raw, l_hip)), L_THIGH))
kn_r = E.vadd(r_hip, E.vmul(E.vnorm(E.vsub(kn_r_raw, r_hip)), L_THIGH))
# 若微调后膝盖高度略偏 0.05，修正踝位置使膝->踝方向水平向后(+Z)长度严格 L_SHIN
ank_l = E.vadd(kn_l, [ -0.01, -0.012, 0.208 ])  # 约 L_SHIN
ank_l = E.vadd(kn_l, E.vmul(E.vnorm([-0.05, -0.05, 1.0]), L_SHIN))
ank_r = E.vadd(kn_r, E.vmul(E.vnorm([0.05, -0.05, 1.0]), L_SHIN))

l_sh = [-0.092, neck[1]-0.004, neck[2]]
r_sh = [0.092, neck[1]-0.004, neck[2]]
wr_l_t = [-0.13, 0.042, l_sh[2] - 0.105]
wr_r_t = [0.13, 0.042, r_sh[2] - 0.105]
el_l, wr_l = E.two_bone(l_sh, wr_l_t, L_UARM, L_FARM, pole=[-0.6, -0.6, -0.2])
el_r, wr_r = E.two_bone(r_sh, wr_r_t, L_UARM, L_FARM, pole=[0.6, -0.6, -0.2])

# 头部从颈根往前(-Z)上方抬头，微侧回眸（绕竖直轴偏转 30°，让五官与颈部分开清晰可见）
U_h = E.vnorm([0.0, 0.86, -0.50])
z_fwd = [0.0, 0.0, -1.0]
F_h = E.vnorm(E.vsub(z_fwd, E.vmul(U_h, E.vdot(z_fwd, U_h))))
# 绕 U_h 把头水平偏转 -30°（向左回眸，用旋转矩阵看五官 x 偏移即可）
F_h = E.rot(F_h, [0, 1, 0], -28.0)
# 左侧向量 L_left = U_h × F_h（上×前 = 左，验证 U=(0,1,0), F=(0,0,-1) → cross=(-1,0,0) = -X 画面左！正确！）
L_left = E.vnorm(E.vcross(U_h, F_h))

nose  = E.vadd(E.vadd(neck, E.vmul(U_h, 0.080)), E.vmul(F_h, 0.016))
r_eye = E.vadd(E.vadd(neck, E.vmul(U_h, 0.106)), E.vmul(L_left, -0.034))
l_eye = E.vadd(E.vadd(neck, E.vmul(U_h, 0.106)), E.vmul(L_left, 0.034))
r_ear = E.vadd(E.vadd(neck, E.vmul(U_h, 0.088)), E.vmul(L_left, -0.062))
l_ear = E.vadd(E.vadd(neck, E.vmul(U_h, 0.088)), E.vmul(L_left, 0.062))

b3d = [
    nose, neck, r_sh, el_r, wr_r, l_sh, el_l, wr_l,
    r_hip, kn_r, ank_r, l_hip, kn_l, ank_l,
    r_eye, l_eye, r_ear, l_ear
]

print("骨长精确度：")
def d(a,b): return round(E.vlen(E.vsub(a,b)),4)
print("  thigh:", d(l_hip,kn_l), d(r_hip,kn_r), "标准", L_THIGH)
print("  shin :", d(kn_l,ank_l), d(kn_r,ank_r), "标准", L_SHIN)
print("  uarm :", d(l_sh,el_l), d(r_sh,el_r), "标准", L_UARM)
print("  farm :", d(el_l,wr_l), d(el_r,wr_r), "标准", L_FARM)
print("  spine:", d(pelvis,neck), "标准", L_SPINE)
print("  肘高度 y:", round(el_l[1],3), round(el_r[1],3), "腕高度 y:", round(wr_l[1],3))
print("  膝盖高度 y:", round(kn_l[1],3), "踝高度 y:", round(ank_l[1],3))

def pinhole(pts, C, T, f=1.5, W=1024, H=1360):
    F = E.vnorm(E.vsub(T, C))
    R = E.vnorm(E.vcross(F, [0.0, 1.0, 0.0]))  # F朝-Z时 R=+X 画面右（左肢 -X 自然在画面左！）
    U = E.vnorm(E.vcross(R, F))
    raw = []
    for p in pts:
        v = E.vsub(p, C)
        zc = max(0.15, E.vdot(v, F))
        raw.append([(E.vdot(v, R) / zc) * f * (H / W), -(E.vdot(v, U) / zc) * f, zc])
    xs = [r[0] for r in raw]; ys = [r[1] for r in raw]
    w_span = max(xs)-min(xs); h_span = max(ys)-min(ys)
    sc = min(0.80/max(w_span,1e-4), 0.66/max(h_span,1e-4))
    cxm = 0.5*(max(xs)+min(xs)); cym = 0.5*(max(ys)+min(ys))
    z_ref = E.vdot(E.vsub(pelvis, C), F)
    out = []
    for nx, ny, zc in raw:
        out.append([round(0.5+(nx-cxm)*sc, 4), round(0.5+(ny-cym)*sc, 4), 1, round(max(0.7,min(1.45,z_ref/zc)), 4)])
    return out

# 镜头：在人后方偏右一点点（C.x=+0.14）、离地高度 0.25m（略低于臀高 0.26m 的低机位仰角）、距离 1.12m
C = [0.14, 0.25, 1.22]
T = [0.0, 0.17, -0.06]
pr = pinhole(b3d, C, T, f=1.45)
bodies = [pr]

# 骨架自审：左侧肢体屏幕 x 全部 < 右侧对应肢体屏幕 x（证明无左右交叉！）
left_ok = all(pr[li][0] < pr[ri][0] for li, ri in [(5,2),(6,3),(7,4),(11,8),(12,9),(13,10)])
print("无左右交叉 (左肢全在画面左、右肢全在右):", left_ok)
print("颈->臀脊柱屏幕长:", round(math.hypot(pr[1][0]-pr[11][0], pr[1][1]-pr[11][1]),3))
print("屏幕y 臀:", round(pr[11][1],3), "膝:", round(pr[12][1],3), "踝:", round(pr[13][1],3), "腕:", round(pr[7][1],3))


# 如需预览，可将 bodies 传给门户 /api/pose 接口渲染
