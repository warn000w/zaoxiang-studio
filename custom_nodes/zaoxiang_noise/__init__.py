"""造相门户 · 噪声缩放节点

包装任意 ComfyUI NOISE 对象，对采样前的初始噪声统一乘一个系数：
  scale < 1 噪声更弱，结果更收敛、更可预测（随机性低）
  scale = 1 标准
  scale > 1 噪声更强，画面更发散、惊喜更多（随机性高）

配合 RandomNoise + SamplerCustomAdvanced 使用，不改变模型权重、不影响其他工作流。
"""


class ScaledNoise:
    def __init__(self, noise, scale):
        self.noise = noise
        self.scale = float(scale)
        # SamplerCustomAdvanced 会读取 noise.seed，从被包装对象透传
        self.seed = getattr(noise, "seed", 0)

    def generate_noise(self, input_latent):
        n = self.noise.generate_noise(input_latent)
        return n * self.scale


class NoiseScaleNode:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "noise": ("NOISE",),
            "scale": ("FLOAT", {"default": 1.0, "min": 0.3, "max": 2.0,
                                "step": 0.05, "round": 0.01}),
        }}

    RETURN_TYPES = ("NOISE",)
    FUNCTION = "make"
    CATEGORY = "sampling/custom_sampling/noise"

    def make(self, noise, scale):
        return (ScaledNoise(noise, scale),)


NODE_CLASS_MAPPINGS = {"ZaoXiang NoiseScale": NoiseScaleNode}
NODE_DISPLAY_NAME_MAPPINGS = {"ZaoXiang NoiseScale": "噪声缩放（造相）"}
