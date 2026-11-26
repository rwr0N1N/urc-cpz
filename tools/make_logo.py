from PIL import Image, ImageDraw, ImageFont, ImageFilter
import math

S = 2048
CYAN = (0, 207, 255)
AMBER = (255, 183, 0)
WHITE = (236, 242, 250)
FONT_B = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"

def lerp(a, b, t): return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))

# fundo: azul-noite com gradiente vertical
bg = Image.new("RGB", (S, S))
px = ImageDraw.Draw(bg)
for y in range(S):
    px.line([(0, y), (S, y)], fill=lerp((7, 14, 30), (12, 38, 78), y / S))
# grelha de pontos discreta (placa de circuito)
dots = Image.new("RGBA", (S, S), (0, 0, 0, 0))
dd = ImageDraw.Draw(dots)
step = S // 16
for gx in range(step // 2, S, step):
    for gy in range(step // 2, S, step):
        dd.ellipse([gx - 5, gy - 5, gx + 5, gy + 5], fill=(60, 110, 170, 60))
bg = Image.alpha_composite(bg.convert("RGBA"), dots)

# máscara de cantos arredondados
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * 0.22), fill=255)

art = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(art)
cx, cy = S * 0.5, S * 0.40

# arcos de "relay" dos dois lados do balão
def arc(radius, width, color, side):
    box = [cx - radius, cy - radius, cx + radius, cy + radius]
    a0, a1 = (-38, 38) if side == "r" else (142, 218)
    d.arc(box, a0, a1, fill=color, width=width)

for r, w, col in ((S * 0.315, int(S * 0.026), CYAN + (255,)),
                  (S * 0.405, int(S * 0.026), CYAN + (150,))):
    arc(r, w, col, "r"); arc(r, w, col, "l")

# balão de chat (forma única: corpo + cauda, contorno e interior por máscaras)
bx0, by0, bx1, by1 = S * 0.285, S * 0.215, S * 0.715, S * 0.585
border = S * 0.026
rad = int(S * 0.075)
tail_o = [(S * 0.345, by1 - S * 0.04), (S * 0.318, S * 0.690), (S * 0.462, by1 - S * 0.04)]
tail_i = [(S * 0.372, by1 - S * 0.07), (S * 0.352, S * 0.640), (S * 0.432, by1 - S * 0.07)]

outer = Image.new("L", (S, S), 0)
od = ImageDraw.Draw(outer)
od.rounded_rectangle([bx0, by0, bx1, by1], radius=rad, fill=255)
od.polygon(tail_o, fill=255)
od.line(tail_o + [tail_o[0]], fill=255, width=int(border * 0.9), joint="curve")
inner = Image.new("L", (S, S), 0)
idr = ImageDraw.Draw(inner)
idr.rounded_rectangle([bx0 + border, by0 + border, bx1 - border, by1 - border], radius=rad - int(border), fill=255)
idr.polygon(tail_i, fill=255)

glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
glow.paste(Image.new("RGBA", (S, S), CYAN + (255,)), (0, 0), outer)
glow = glow.filter(ImageFilter.GaussianBlur(S * 0.02))
art = Image.alpha_composite(art, glow)
art.paste(Image.new("RGBA", (S, S), CYAN + (255,)), (0, 0), outer)
art.paste(Image.new("RGBA", (S, S), (5, 12, 26, 255)), (0, 0), inner)
d = ImageDraw.Draw(art)

# prompt  >_  dentro do balão
lw = int(S * 0.05)
chev = [(S * 0.385, S * 0.305), (S * 0.475, S * 0.40), (S * 0.385, S * 0.495)]
d.line(chev, fill=AMBER + (255,), width=lw, joint="curve")
for p in (chev[0], chev[2]):
    d.ellipse([p[0] - lw / 2, p[1] - lw / 2, p[0] + lw / 2, p[1] + lw / 2], fill=AMBER + (255,))
d.rounded_rectangle([S * 0.525, S * 0.462, S * 0.625, S * 0.462 + lw], radius=lw // 3, fill=CYAN + (255,))

# nós da rede nas pontas dos arcos
for sx in (-1, 1):
    for r in (S * 0.315, S * 0.405):
        ang = math.radians(38)
        x = cx + sx * r * math.cos(ang)
        y = cy - r * math.sin(ang) * (1 if True else -1)
        for yy in (y, 2 * cy - y):
            rr = S * 0.016
            d.ellipse([x - rr, yy - rr, x + rr, yy + rr], fill=WHITE + (255,))

# palavra  URC
font = ImageFont.truetype(FONT_B, int(S * 0.19))
word = "URC"
track = int(S * 0.025)
widths = [d.textlength(ch, font=font) for ch in word]
total = sum(widths) + track * (len(word) - 1)
x = (S - total) / 2
ty = S * 0.745
for ch, w in zip(word, widths):
    d.text((x, ty), ch, font=font, fill=WHITE + (255,))
    x += w + track
# sublinhado âmbar curto
d.rounded_rectangle([S * 0.40, S * 0.945, S * 0.60, S * 0.945 + S * 0.016], radius=S // 120, fill=AMBER + (255,))

final = Image.alpha_composite(bg, art)
# contorno interior fino
ImageDraw.Draw(final).rounded_rectangle([S * 0.012, S * 0.012, S * 0.988, S * 0.988], radius=int(S * 0.21),
                                         outline=(0, 207, 255, 70), width=int(S * 0.008))
out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
out.paste(final, (0, 0), mask)
master = out.resize((512, 512), Image.LANCZOS)
master.save("urc_logo.png")

# folha de teste de legibilidade: 512, 128, 64, 48 (ampliados com vizinho mais próximo)
sheet = Image.new("RGBA", (512 + 3 * 150, 512), (24, 26, 32, 255))
sheet.paste(master, (0, 0), master)
x = 520
for s in (128, 64, 48):
    small = out.resize((s, s), Image.LANCZOS)
    big = small.resize((128, 128), Image.NEAREST)
    sheet.paste(big, (x, 20), big)
    x += 150
sheet.save("preview.png")
print("ok")
