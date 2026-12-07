from PIL import Image
import os

base_dir = r"C:\Users\Administrator\Downloads\EspritCode_Agent_Harness\EspritCode_Agent_Harness"
img_dir = os.path.join(base_dir, "docs", "img")
images = []
for fname in ["webui-clair.png", "webui-sombre.png", "webui-conversation_dark.png"]:
    path = os.path.join(img_dir, fname)
    if os.path.exists(path):
        img = Image.open(path)
        # Resize to same width for consistency
        if img.width > 800:
            ratio = 800 / img.width
            img = img.resize((800, int(img.height * ratio)), Image.Resampling.LANCZOS)
        images.append(img)
        print(f"Loaded {fname}: {img.size}")
    else:
        print(f"NOT FOUND: {path}")

if len(images) == 3:
    # Create animated GIF
    gif_path = os.path.join(img_dir, "webui-carousel.gif")
    images[0].save(
        gif_path,
        save_all=True,
        append_images=images[1:],
        duration=3000,  # 3 seconds per frame
        loop=0,  # infinite loop
        optimize=True
    )
    print(f"Created {gif_path}")
else:
    print(f"Only {len(images)} images loaded")