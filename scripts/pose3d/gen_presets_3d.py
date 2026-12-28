import sys, json, math
from pathlib import Path
sys.path.insert(0, r"C:\Users\ROG\AppData\Local\DoubaoWork\User Data\Default\.doubaowork\agent_mode\workspace\.sessions\38454542573563906\agents\m_0cwedWuuiho")
from sk3d_engine import make_pose, transform_b3d, project_pose, lay_on_bed
from PIL import Image, ImageDraw, ImageFont

# 常用局部目标构造辅助（基于 ctx：骨盆 pelvis、颈 neck、脊柱 U、前 F、左 L、肩/髋）
def side_hand(side, out=0.0, up=0.0, fwd=0.0):
    """以同侧髋/骨盆为基准：side='l'(+L) 或 'r'(-L)，返回相对骨盆的偏移函数"""
    s = 1.0 if side == 'l' else -1.0
    def f(ctx):
        base = ctx['pelvis']
        return [
            base[0] + ctx['L'][0]*(s*(0.10 + out)) + ctx['U'][0]*up + ctx['F'][0]*fwd,
            base[1] + ctx['L'][1]*(s*(0.10 + out)) + ctx['U'][1]*up + ctx['F'][1]*fwd,
            base[2] + ctx['L'][2]*(s*(0.10 + out)) + ctx['U'][2]*up + ctx['F'][2]*fwd,
        ]
    return f

def waist_hand(side):
    s = 1.0 if side == 'l' else -1.0
    def f(ctx):
        p = ctx['pelvis']
        # 手放在腰胯上方侧面，肘自然外张
        return [p[0]+ctx['L'][0]*s*0.085 + ctx['U'][0]*0.045 + ctx['F'][0]*0.03,
                p[1]+ctx['L'][1]*s*0.085 + ctx['U'][1]*0.045 + ctx['F'][1]*0.03,
                p[2]+ctx['L'][2]*s*0.085 + ctx['U'][2]*0.045 + ctx['F'][2]*0.03]
    return f

PRESETS = []
def add(pid, name, mode, tier, desc, bodies, cam=None, yaw_p=0.0, pitch_p=0.0):
    c = {'yaw': yaw_p, 'pitch': pitch_p}
    if cam: c.update(cam)
    proj_bodies = [project_pose(b, c) for b in bodies]
    item = {
        "id": pid, "name": name, "mode": mode, "tier": tier, "pose_desc": desc,
        "bodies": proj_bodies,
        "b3d": [[[round(p[0],4), round(p[1],4), round(p[2],4)] for p in b] for b in bodies],
        "cam": c,
    }
    PRESETS.append(item)

# ==================== 单人 SFW（20 个） ====================
add('stand', '自然松弛站', 'single', 'sfw', '自然站立，重心略放一侧，神态放松',
    [make_pose(pelvis=(0,0.475,0), spine_tilt=2, lwrist=side_hand('l',0.0,-0.32,0.02))])
add('s_curve', 'S曲线侧颜站', 'single', 'sfw', '身体侧转微摆胯呈S曲线，头转向镜头',
    [make_pose(pelvis=(0,0.475,0), torso_yaw=28, spine_tilt=-5, head_yaw=-24, lwrist=side_hand('l',0.04,-0.28,0.08))])
add('stand_side', '侧身回眸站', 'single', 'sfw', '侧身站立回眸看向镜头',
    [make_pose(pelvis=(0,0.475,0), torso_yaw=68, head_yaw=-55, lwrist=side_hand('l',0.02,-0.3,0.05))])
add('hips', '单手叉腰', 'single', 'sfw', '单手叉腰，另一手自然垂落，重心侧放',
    [make_pose(pelvis=(0.02,0.475,0), spine_tilt=-4, lwrist=waist_hand('l'), lelbow_pole=lambda c:[c['L'][0],-0.1,c['L'][2]], rwrist=side_hand('r',0.02,-0.34,0.05))])
add('hips_both', '双手叉腰英气', 'single', 'sfw', '双手叉腰挺胸站立，气场自信',
    [make_pose(pelvis=(0,0.478,0), spine_lean=-4, lwrist=waist_hand('l'), rwrist=waist_hand('r'), lelbow_pole=lambda c:[c['L'][0]*1.4,0,c['L'][2]], relbow_pole=lambda c:[-c['L'][0]*1.4,0,-c['L'][2]])])
add('cross_arms', '抱臂慵懒', 'single', 'sfw', '双臂在胸前交叉抱臂，身体微侧',
    [make_pose(pelvis=(0,0.475,0), torso_yaw=12, lwrist=lambda c:[c['neck'][0]-c['L'][0]*0.04+c['F'][0]*0.12, c['neck'][1]-0.10, c['neck'][2]+c['L'][1]*0+c['F'][2]*0.12], rwrist=lambda c:[c['neck'][0]+c['L'][0]*0.05+c['F'][0]*0.13, c['neck'][1]-0.13, c['neck'][2]+c['F'][2]*0.13], lelbow_pole=lambda c:[c['L'][0]*0.6,-1,c['L'][2]*0.6], relbow_pole=lambda c:[-c['L'][0]*0.6,-1,-c['L'][2]*0.6])])
add('arms_up', '伸懒腰举手', 'single', 'sfw', '双臂向上舒展举起，身体微后仰拉伸',
    [make_pose(pelvis=(0,0.48,0), spine_lean=-8, lwrist=lambda c:[c['neck'][0]+c['L'][0]*0.12, c['neck'][1]+0.28, c['neck'][2]+c['L'][2]*0.12], rwrist=lambda c:[c['neck'][0]-c['L'][0]*0.12, c['neck'][1]+0.29, c['neck'][2]-c['L'][2]*0.12])])
add('walk', '迈步街拍走姿', 'single', 'sfw', '迈步行走中，一腿前迈一腿在后，双臂自然摆动',
    [make_pose(pelvis=(0,0.465,0), torso_yaw=14, lankle=lambda c:[c['pelvis'][0]+0.05,0.04,c['pelvis'][2]+0.22], rankle=lambda c:[c['pelvis'][0]-0.05,0.07,c['pelvis'][2]-0.22], lwrist=lambda c:[c['pelvis'][0]+0.12,0.16,c['pelvis'][2]-0.14], rwrist=lambda c:[c['pelvis'][0]-0.12,0.18,c['pelvis'][2]+0.14], rknee_pole=lambda c:[0,0.5,1])])
add('stairs', '抬腿上台阶', 'single', 'sfw', '一腿抬起踩在高处台阶，另一腿支撑',
    [make_pose(pelvis=(0,0.48,0), spine_lean=10, lankle=lambda c:[c['pelvis'][0]+0.06,0.20,c['pelvis'][2]+0.16], rankle=lambda c:[c['pelvis'][0]-0.06,0.04,c['pelvis'][2]-0.04], lwrist=side_hand('l',0.03,-0.28,0.10))])
add('sit_chair', '椅子正坐优雅', 'single', 'sfw', '坐在椅腿上双脚踩地，双腿并拢微斜，手放膝上',
    [make_pose(pelvis=(0,0.265,0), spine_lean=4, lankle=lambda c:[0.05,0.04,0.25], rankle=lambda c:[-0.04,0.04,0.23], lwrist=lambda c:[0.07,0.27,0.22], rwrist=lambda c:[-0.05,0.27,0.22], lknee_pole=lambda c:[0,1,0.6], rknee_pole=lambda c:[0,1,0.6])])
add('sit_cross', '盘腿坐地', 'single', 'sfw', '盘腿坐在地面，双手搭在膝盖上',
    [make_pose(pelvis=(0,0.11,0), spine_lean=6, lankle=lambda c:[-0.06,0.05,0.16], rankle=lambda c:[0.08,0.06,0.14], lwrist=lambda c:[0.14,0.14,0.16], rwrist=lambda c:[-0.14,0.14,0.16])])
add('sit_floor_side', '侧坐伸腿', 'single', 'sfw', '坐在地面，一条腿向前伸展一条腿曲起',
    [make_pose(pelvis=(0,0.11,0), torso_yaw=-18, spine_lean=-8, lankle=lambda c:[0.16,0.04,0.30], rankle=lambda c:[-0.08,0.22,0.20], rwrist=lambda c:[-0.05,0.23,0.21], lwrist=lambda c:[0.12,0.16,0.12])])
add('squat', '自然深蹲', 'single', 'sfw', '屈膝蹲下，双手搭在膝盖上，抬头看镜头',
    [make_pose(pelvis=(0,0.27,0), spine_lean=22, head_pitch=-12, lankle=lambda c:[0.08,0.04,0.05], rankle=lambda c:[-0.08,0.04,0.05], lknee_pole=lambda c:[0.3,1.2,1], rknee_pole=lambda c:[-0.3,1.2,1], lwrist=lambda c:[0.10,0.31,0.17], rwrist=lambda c:[-0.10,0.31,0.17])])
add('kneel_sit', '跪坐乖巧', 'single', 'sfw', '跪坐在地上，臀部落在小腿脚跟间，双手放腿前',
    [make_pose(pelvis=(0,0.16,0), spine_lean=-4, lankle=lambda c:[0.07,0.05,-0.22], rankle=lambda c:[-0.07,0.05,-0.22], lknee_pole=lambda c:[0,0.3,1], rknee_pole=lambda c:[0,0.3,1], lwrist=lambda c:[0.06,0.13,0.13], rwrist=lambda c:[-0.06,0.13,0.13])])
add('lean_wall', '倚墙交叉腿', 'single', 'sfw', '背靠墙慵懒倚靠，双脚交叉脚踝',
    [make_pose(pelvis=(0,0.47,-0.03), spine_lean=-10, head_pitch=8, lankle=lambda c:[-0.04,0.04,0.06], rankle=lambda c:[0.05,0.04,-0.01], lwrist=waist_hand('l'), rwrist=side_hand('r',0.08,-0.32,0.02))])
add('hand_head', '撩发回眸', 'single', 'sfw', '一手抬起轻撩头发，另一手叉腰，头微侧',
    [make_pose(pelvis=(0,0.475,0), head_yaw=-12, lwrist=lambda c:[c['neck'][0]+c['L'][0]*0.09, c['neck'][1]+0.10, c['neck'][2]+c['F'][0]*0.05], lelbow_pole=lambda c:[c['L'][0]*1.5,0.2,c['L'][2]], rwrist=waist_hand('r'))])
add('turn_head', 'S型回眸', 'single', 'sfw', '身体背侧对镜头，转头回眸一笑',
    [make_pose(pelvis=(0,0.475,0), torso_yaw=52, spine_tilt=4, head_yaw=-78, lwrist=lambda c:[c['pelvis'][0]-0.12,c['pelvis'][1]+0.12,c['pelvis'][2]+0.10])])
add('jump', '轻盈跃起', 'single', 'sfw', '双脚离地轻盈跳起，双臂展开，一腿微屈一腿后抬',
    [make_pose(pelvis=(0,0.58,0), spine_lean=-6, lankle=lambda c:[0.12,0.14,0.05], rankle=lambda c:[-0.12,0.22,-0.08], lwrist=lambda c:[0.26,0.82,0.04], rwrist=lambda c:[-0.26,0.78,0.0], lknee_pole=lambda c:[0,0.5,1], rknee_pole=lambda c:[0,0.5,1])], pitch_p=6)
add('pocket', '手插口袋酷站', 'single', 'sfw', '双手插进裤兜，肩膀放松微低头',
    [make_pose(pelvis=(0,0.475,0), torso_yaw=10, head_pitch=8, lwrist=waist_hand('l'), rwrist=waist_hand('r'), lelbow_pole=lambda c:[c['L'][0],-0.6,-0.2], relbow_pole=lambda c:[-c['L'][0],-0.6,-0.2])])
add('sit_edge', '坐高台垂腿', 'single', 'sfw', '坐在高台边缘，双腿自然下垂离地',
    [make_pose(pelvis=(0,0.36,0), spine_lean=6, lankle=lambda c:[0.06,0.11,0.20], rankle=lambda c:[-0.06,0.12,0.21], lwrist=lambda c:[0.12,0.34,0.12], rwrist=lambda c:[-0.12,0.34,0.12], lknee_pole=lambda c:[0,0.8,1], rknee_pole=lambda c:[0,0.8,1])])

# ==================== 单人 NSFW / 人体展示（14 个，比例自然不做怪异鬼畜） ====================
add('stand_contra', '裸体经典站姿', 'single', 'nsfw', '正面自然站立展示身体，双臂微离身体',
    [make_pose(pelvis=(0,0.475,0), spine_tilt=2, lwrist=side_hand('l',0.08,-0.30,0.03), rwrist=side_hand('r',0.08,-0.30,0.03))])
add('reach_camera', '伸手向镜头透视', 'single', 'nsfw', '身体稍后仰，一手斜伸向镜头形成强烈近大远小透视',
    [make_pose(pelvis=(0,0.475,0), spine_lean=-12, lwrist=lambda c:[c['l_sh'][0]+0.11, c['l_sh'][1]+0.05, c['l_sh'][2]+0.25], lelbow_pole=lambda c:[0.5,-0.6,-0.2], rwrist=side_hand('r',0.1,-0.30,0.0))], cam={'D':1.6,'pitch':8,'zoom':1.02})
add('high_angle', '高机位俯视看镜头', 'single', 'nsfw', '高机位俯拍视角，人物抬头看向镜头',
    [make_pose(pelvis=(0,0.475,0), head_pitch=30, lwrist=side_hand('l',0.06,-0.28,0.08), rwrist=side_hand('r',0.06,-0.28,0.08))], cam={'pitch':34,'zoom':1.02,'cy':0.50})
add('low_angle', '低机位仰拍站姿', 'single', 'nsfw', '低机位仰拍视角，腿线修长，人物微前倾',
    [make_pose(pelvis=(0,0.475,0), spine_lean=6, head_pitch=-14, lwrist=side_hand('l',0.08,-0.32,0.02), rwrist=waist_hand('r'))], cam={'pitch':-25,'D':2.0,'zoom':1.02,'cy':0.58})

# 用放倒平躺模型生成真正横躺床面、脸朝上的仰卧/侧卧
b_sup1 = lay_on_bed(make_pose(pelvis=(0,0.475,0), lwrist=side_hand('l',0.14,-0.28,0.02), rwrist=side_hand('r',0.14,-0.28,0.02), lankle=lambda c:[0.12,0.04,0.02], rankle=lambda c:[-0.11,0.04,-0.01]), head_dir=1)
add('supine', '床上仰卧舒展', 'single', 'nsfw', '平躺在床上脸朝上，四肢自然舒展放松，镜头斜俯拍',
    [b_sup1], cam={'pitch':44,'focusY':0.09,'cy':0.50,'zoom':0.95})
b_sup2 = lay_on_bed(make_pose(pelvis=(0,0.475,0), lwrist=lambda c:[0.26,0.84,0.04], rwrist=lambda c:[-0.26,0.84,0.04], lelbow_pole=lambda c:[1,0.1,0.2], relbow_pole=lambda c:[-1,0.1,0.2], lankle=lambda c:[0.11,0.04,0.03], rankle=lambda c:[-0.10,0.04,-0.01]), head_dir=-1)
add('supine_up', '仰卧举臂过头', 'single', 'nsfw', '仰卧在床上，双臂举过头顶，身体完全展开',
    [b_sup2], cam={'pitch':46,'focusY':0.09,'cy':0.50,'zoom':0.95})
# 侧卧：站立侧身屈膝后放倒并向侧面翻转约 70° 让脸朝斜上方
b_side = make_pose(pelvis=(0,0.475,0), lankle=lambda c:[0.06,0.04,0.18], rankle=lambda c:[-0.05,0.04,0.12], lwrist=lambda c:[0.10,0.88,0.06], rwrist=lambda c:[0.14,0.40,0.16])
# 放倒并滚转身体侧面贴地
b_side_lay = []
from sk3d_engine import rot as _rot, vadd as _va, vsub as _vs, vmul as _vm
_hm = _vm(_va(b_side[8], b_side[11]), 0.5)
for _p in b_side:
    _q = [_p[0]-_hm[0], _p[1]-_hm[1], _p[2]-_hm[2]]
    _q = _rot(_q, [1,0,0], -78.0)  # 大角度放倒略侧
    _q = _rot(_q, [0,1,0], -75.0)  # 沿 X 斜躺
    b_side_lay.append(_q)
_my = min(p[1] for p in b_side_lay); _mx = (max(p[0] for p in b_side_lay)+min(p[0] for p in b_side_lay))*0.5
b_side_lay = [[round(p[0]-_mx,4), round(p[1]-_my+0.08,4), round(p[2],4)] for p in b_side_lay]
add('side_lying', '侧卧慵懒撑头', 'single', 'nsfw', '侧躺在床上，一手撑头，双腿一前一后自然屈叠',
    [b_side_lay], cam={'pitch':44,'focusY':0.10,'cy':0.50,'zoom':0.95})
# 俯卧撑起：俯卧（脸朝下）趴在床上，上身由手臂撑起，双腿后伸
b_pr = make_pose(pelvis=(0,0.16,0.0), spine_lean=48, head_pitch=-20, ground_ankles=False,
                 lankle=lambda c:[0.08,0.06,-0.36], rankle=lambda c:[-0.08,0.06,-0.36],
                 lwrist=lambda c:[0.11,0.06,0.26], rwrist=lambda c:[-0.11,0.06,0.26])
# 把身体轴线放平一点再转横
_bq = []
for _p in b_pr:
    _q = [_p[0], _p[1]-0.16, _p[2]]
    _q = _rot(_q, [0,1,0], 90.0)  # 转成沿 X 轴趴卧（头在右或左）
    _bq.append(_q)
_my = min(p[1] for p in _bq); _mx = (max(p[0] for p in _bq)+min(p[0] for p in _bq))*0.5
b_prone_lay = [[round(p[0]-_mx,4), round(p[1]-_my+0.08,4), round(p[2],4)] for p in _bq]
add('prone_up', '俯卧撑起上半身', 'single', 'nsfw', '趴在床上，用手臂撑起上半身抬头，双腿向后伸直',
    [b_prone_lay], cam={'pitch':34,'focusY':0.16,'cy':0.52,'zoom':1.0})
add('all_fours', '四肢撑地（猫式）', 'single', 'nsfw', '双手双膝撑地，躯干接近水平，抬头看向前方',
    [make_pose(pelvis=(0,0.34,-0.10), spine_lean=76, head_pitch=-58,
               lankle=lambda c:[0.07,0.05,-0.28], rankle=lambda c:[-0.07,0.05,-0.28],
               lwrist=lambda c:[0.11,0.04,0.30], rwrist=lambda c:[-0.11,0.04,0.30], lknee_pole=lambda c:[0,-0.4,1], rknee_pole=lambda c:[0,-0.4,1])], cam={'pitch':26,'focusY':0.22,'cy':0.55,'zoom':1.15})
add('sit_spread', '坐地后撑', 'single', 'nsfw', '坐在地上身体后仰双手撑在身后，双腿自然前伸分开',
    [make_pose(pelvis=(0,0.11,0), spine_lean=-32, head_pitch=20, ground_ankles=False,
               lankle=lambda c:[0.16,0.05,0.30], rankle=lambda c:[-0.16,0.05,0.30],
               lwrist=lambda c:[0.15,0.05,-0.22], rwrist=lambda c:[-0.15,0.05,-0.22])], cam={'pitch':28,'focusY':0.18,'cy':0.54,'zoom':1.10})
add('kneel_lean', '跪姿前倾', 'single', 'nsfw', '双膝跪地身体前倾，双手向前撑地',
    [make_pose(pelvis=(0,0.24,0), spine_lean=44, head_pitch=-22,
               lankle=lambda c:[0.07,0.05,-0.18], rankle=lambda c:[-0.07,0.05,-0.18],
               lwrist=lambda c:[0.12,0.05,0.30], rwrist=lambda c:[-0.12,0.05,0.30], lknee_pole=lambda c:[0,0.5,1], rknee_pole=lambda c:[0,0.5,1])], cam={'pitch':22,'focusY':0.20,'cy':0.55,'zoom':1.12})
add('kneel_back', '跪坐后仰展示', 'single', 'nsfw', '跪坐，上身向后仰起，双臂展开',
    [make_pose(pelvis=(0,0.16,0), spine_lean=-20, head_pitch=18,
               lankle=lambda c:[0.07,0.05,-0.21], rankle=lambda c:[-0.07,0.05,-0.21],
               lwrist=lambda c:[0.30,0.28,0.05], rwrist=lambda c:[-0.30,0.28,0.05], lknee_pole=lambda c:[0,0.4,1], rknee_pole=lambda c:[0,0.4,1])], pitch_p=14)
add('squat_nude', '蹲姿抱膝', 'single', 'nsfw', '蹲在地上双臂环抱膝盖，头靠膝上',
    [make_pose(pelvis=(0,0.27,0), spine_lean=30, head_pitch=-10,
               lankle=lambda c:[0.07,0.04,0.05], rankle=lambda c:[-0.07,0.04,0.05], lknee_pole=lambda c:[0.3,1.4,1], rknee_pole=lambda c:[-0.3,1.4,1],
               lwrist=lambda c:[-0.05,0.34,0.18], rwrist=lambda c:[0.05,0.33,0.19])])

# ==================== 双人 SFW（8 个） ====================
def pair(bA, bB):
    return [bA, bB]

bL_std = make_pose(pelvis=(0,0.475,0))
bR_std = make_pose(pelvis=(0,0.475,0))

add('c_stand', '并肩而立', 'couple', 'sfw', '两人自然并肩站立，间距适中',
    [transform_b3d(bL_std, dx=-0.21, yaw=6), transform_b3d(bR_std, dx=0.21, yaw=-6)])

# 一坐一站：左坐椅右站立
bSit = make_pose(pelvis=(0,0.265,0), lankle=lambda c:[0.05,0.04,0.25], rankle=lambda c:[-0.05,0.04,0.25], lwrist=lambda c:[0.06,0.27,0.21], rwrist=lambda c:[-0.06,0.27,0.21])
add('c_sit_stand', '一坐一站', 'couple', 'sfw', '左边一人坐椅子上，右边一人站在旁边，距离自然',
    [transform_b3d(bSit, dx=-0.20), transform_b3d(make_pose(pelvis=(0,0.475,0)), dx=0.20)])

# 背靠背：一个面朝镜头(+Z)，一个背对(yaw 180 朝向 -Z)，背部 z 贴近（yaw 转身）
bBackA = make_pose(pelvis=(0,0.475,0), torso_yaw=0, head_yaw=20, lwrist=side_hand('l',0.03,-0.3,0.02), rwrist=side_hand('r',0.03,-0.3,0.02))
bBackB = make_pose(pelvis=(0,0.475,0), torso_yaw=180, head_yaw=-20, lwrist=side_hand('l',0.03,-0.3,0.02), rwrist=side_hand('r',0.03,-0.3,0.02))
# torso_yaw=180 时 F_sp 朝 -Z，骨盆在 z=0.045 让背部相贴（A 背在 z=-0.04，B 背在 z=+0.04 两侧靠拢）
bBackA = transform_b3d(bBackA, dz=0.05)
bBackB = transform_b3d(bBackB, dz=-0.05)
bBackA = transform_b3d(bBackA, dx=0.0, dz=0.052)
bBackB = transform_b3d(bBackB, dx=0.0, dz=-0.052)
add('c_back_to_back', '真背靠背', 'couple', 'sfw', '两人背靠背站立，一人面朝镜头一人背对',
    [bBackA, bBackB], cam={'zoom':1.02}, yaw_p=-80)

# 牵手：左人右手与右人左手牵在中间同一个点
bHandL = make_pose(pelvis=(-0.19,0.475,0), torso_yaw=10, lwrist=lambda c:[0.0,0.20,0.06], rwrist=side_hand('r',0.04,-0.32,0.02))
# 注意上面 lwrist 函数返回固定世界点 [0,0.20,0.06] 可行！
bHandL = make_pose(pelvis=(-0.19,0.475,0), torso_yaw=8, lwrist=lambda c:[0.0,0.20,0.06])
bHandR = make_pose(pelvis=(0.19,0.475,0), torso_yaw=-8, rwrist=lambda c:[0.0,0.20,0.06])
add('c_hand', '牵手漫步', 'couple', 'sfw', '两人面对面侧站牵手，相邻的手握在一起',
    [bHandL, bHandR], cam={'zoom':1.02}, yaw_p=-10)

# 搭肩：左人左手搭在右人肩上
bShL = make_pose(pelvis=(-0.17,0.475,0), lwrist=lambda c:[0.03, 0.73, 0.02])
bShR = make_pose(pelvis=(0.17,0.475,0), rwrist=side_hand('r',0.08,-0.28,0.05))
add('c_shoulder', '搂肩亲密', 'couple', 'sfw', '一人手臂搭在另一人肩上，关系亲密',
    [bShL, bShR], yaw_p=12)

# 前后错位：一人近处大一人远处小，透视大小自动拉开
bFront = make_pose(pelvis=(0,0.475,0), head_yaw=20)
bBackP = make_pose(pelvis=(0,0.475,0))
bFront = transform_b3d(bFront, dx=-0.12, dz=0.34, scale=1.0)
bBackP = transform_b3d(bBackP, dx=0.16, dz=-0.42, scale=1.0)
add('c_stagger', '前后景深错位', 'couple', 'sfw', '一人站前景一人站后景，近大远小透视错位',
    [bFront, bBackP], cam={'zoom':1.0})

# 相拥：两人面对面，双臂环抱对方背部
bHugA = make_pose(pelvis=(0.0,0.475,0.07), torso_yaw=8,
                  lwrist=lambda c:[0.06,0.50,-0.10], rwrist=lambda c:[-0.12,0.48,-0.10], lelbow_pole=lambda c:[0.6,-0.3,0.8], relbow_pole=lambda c:[-0.6,-0.3,0.8])
bHugB = make_pose(pelvis=(0.0,0.475,-0.07), torso_yaw=172,
                  lwrist=lambda c:[-0.08,0.50,0.10], rwrist=lambda c:[0.10,0.48,0.10], lelbow_pole=lambda c:[0.6,-0.3,-0.8], relbow_pole=lambda c:[-0.6,-0.3,-0.8])
add('c_hug', '面对面相拥', 'couple', 'sfw', '两人面对面贴近相拥，手臂环在对方背上',
    [bHugA, bHugB], cam={'zoom':1.04}, yaw_p=-68)

# 双人透视：一个伸手向镜头一个在后
bP1 = make_pose(pelvis=(0,0.475,0), lwrist=lambda c:[c['L'][0]*0.05, c['neck'][1]+0.05, c['neck'][2]+0.42])
bP2 = make_pose(pelvis=(0,0.475,0))
bP1 = transform_b3d(bP1, dx=-0.17, dz=0.20)
bP2 = transform_b3d(bP2, dx=0.20, dz=-0.22)
add('c_dual_persp', '前后呼应透视', 'couple', 'sfw', '前景人物手伸向镜头，后景人物自然站立',
    [bP1, bP2], cam={'zoom':1.05})

# ==================== 双人 NSFW（6 个精选） ====================
bKs = make_pose(pelvis=(0,0.16,0), lankle=lambda c:[0.07,0.05,-0.21], rankle=lambda c:[-0.07,0.05,-0.21], lwrist=lambda c:[0.06,0.14,0.12], rwrist=lambda c:[-0.06,0.14,0.12])
add('c_kneel_stand', '一跪一坐一站对比', 'couple', 'nsfw', '左边一人跪坐在地，右边一人站立在旁',
    [transform_b3d(bKs, dx=-0.20), transform_b3d(bL_std, dx=0.20)], cam={'zoom':1.04}, pitch_p=14)

bL1 = lay_on_bed(make_pose(pelvis=(0,0.475,0), lwrist=side_hand('l',0.12,-0.28,0.02), rwrist=side_hand('r',0.12,-0.28,0.02), lankle=lambda c:[0.11,0.04,0.01], rankle=lambda c:[-0.10,0.04,0.0]), head_dir=1)
add('c_lying_pair', '并排仰卧错开', 'couple', 'nsfw', '两人并排躺在床上，上下错开自然舒展',
    [transform_b3d(bL1, dx=-0.06, dz=0.12), transform_b3d(bL1, dx=0.08, dz=-0.16)], cam={'pitch':44,'focusY':0.09,'cy':0.50,'zoom':0.86})

add('c_allfours_front', '一前一后前后呼应', 'couple', 'nsfw', '一人在前跪撑，另一人在后站立，前后透视层次',
    [transform_b3d(make_pose(pelvis=(0,0.34,-0.10), spine_lean=76, head_pitch=-58, lankle=lambda c:[0.07,0.05,-0.28], rankle=lambda c:[-0.07,0.05,-0.28], lwrist=lambda c:[0.11,0.04,0.30], rwrist=lambda c:[-0.11,0.04,0.30]), dx=-0.06, dz=0.26),
     transform_b3d(bL_std, dx=0.14, dz=-0.20)], cam={'zoom':1.04}, pitch_p=26)

add('c_kneel_stand2', '近处跪姿远处站', 'couple', 'nsfw', '前景一人跪坐近景，背景一人站立',
    [transform_b3d(bKs, dx=-0.12, dz=0.32), transform_b3d(bL_std, dx=0.18, dz=-0.28)], cam={'zoom':1.05}, pitch_p=16)

bSp = make_pose(pelvis=(0,0.11,0), spine_lean=-32, head_pitch=20, ground_ankles=False, lankle=lambda c:[0.16,0.05,0.30], rankle=lambda c:[-0.16,0.05,0.30], lwrist=lambda c:[0.15,0.05,-0.22], rwrist=lambda c:[-0.15,0.05,-0.22])
add('c_sit_and_stand_nude', '坐地前伸与站立', 'couple', 'nsfw', '一人坐地后撑双腿前伸，另一人站立在侧后方',
    [transform_b3d(bSp, dx=-0.14, dz=0.12), transform_b3d(bL_std, dx=0.22, dz=-0.15)], cam={'zoom':1.04}, pitch_p=24)

bBackC = transform_b3d(bBackA, dx=0.0, dz=0.05)
bBackD = transform_b3d(bBackB, dx=0.0, dz=-0.05)
add('c_back_close', '背贴背侧面视角', 'couple', 'nsfw', '两人背对背贴靠站立，镜头侧向展现重叠与纵深',
    [bBackC, bBackD], cam={'zoom':1.05}, yaw_p=-78)

# 更新 pose_presets.json（保留原有 version/canvas/joints/tiers，替换 presets 列表）
p_path = Path(r"D:\ZaoXiang\app\pose_presets.json")
old = json.loads(p_path.read_text(encoding="utf-8"))
out = {
    "version": 2,
    "canvas": old.get("canvas", {"width": 1024, "height": 1360}),
    "joints": old["joints"],
    "tiers": old["tiers"],
    "presets": PRESETS,
}
p_path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
print("Wrote", len(PRESETS), "presets to pose_presets.json")

# 画自审网格图（用 bodies 的 px,py 和 s 画圆点大小）
cols = 6
cw, ch = 220, 315
rows = (len(PRESETS) + cols - 1) // cols
sheet = Image.new("RGB", (cols*cw, rows*ch), (22, 17, 25))
d = ImageDraw.Draw(sheet)
font = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 14)
LIMBS = [[1,2],[1,5],[2,3],[3,4],[5,6],[6,7],[1,8],[8,9],[9,10],[1,11],[11,12],[12,13],[1,0],[0,14],[14,16],[0,15],[15,17]]
COLORS = ['#ff0000','#ff5500','#ffaa00','#ffff00','#aaff00','#55ff00','#00ff00','#00ff55','#00ffaa','#00ffff','#00aaff','#0055ff','#0000ff','#5500ff','#aa00ff','#ff00ff','#ff00aa','#ff0055']

for idx, p in enumerate(PRESETS):
    ox = (idx % cols)*cw
    oy = (idx // cols)*ch
    bx, by, bw, bh = ox+36, oy+30, 148, 212
    d.rectangle([bx,by,bx+bw,by+bh], outline=(70,60,75))
    for bi, body in enumerate(p["bodies"]):
        col_alpha = 1.0 if bi == 0 else 0.75
        for j,(k1,k2) in enumerate(LIMBS):
            a, b = body[k1], body[k2]
            s_avg = (a[3]+b[3])*0.5
            d.line([(bx+a[0]*bw, by+a[1]*bh),(bx+b[0]*bw, by+b[1]*bh)], fill=COLORS[j], width=max(2, int(round(3.5*s_avg))))
        for k, pt in enumerate(body):
            px, py, s = bx+pt[0]*bw, by+pt[1]*bh, pt[3]
            r = max(2.0, 3.5*s)
            d.ellipse([px-r, py-r, px+r, py+r], fill=COLORS[k])
    d.text((ox+8, oy+6), f"{idx+1}.{p['name']}", font=font, fill=(240,228,236))
    d.text((ox+8, oy+246), f"{p['mode']}/{p['tier']}", font=ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 11), fill=(170,155,168))

out_img = Path(r"C:\Users\ROG\AppData\Local\DoubaoWork\User Data\Default\.doubaowork\agent_mode\workspace\.sessions\38454542573563906\agents\m_0cwedWuuiho\new_presets_grid.png")
sheet.save(out_img)
print("Saved new presets grid:", out_img)
