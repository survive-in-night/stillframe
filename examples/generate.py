"""Generate the Paper Studies demo images. Run with Python and Pillow."""
from pathlib import Path
from PIL import Image, ImageDraw

def main():
    folder = Path(__file__).parent / "paper-studies"
    folder.mkdir(exist_ok=True)
    palettes = [
        ("#eae1cb", "#a84832", "#253c42"), ("#d8dfd4", "#3b5752", "#d39552"),
        ("#f2e4d3", "#c99882", "#3c3748"), ("#dce1db", "#647987", "#d1a750"),
        ("#eadbc7", "#7a493b", "#495948"), ("#e7dcbf", "#b78d46", "#44535d"),
    ]
    for index, (paper, ink, accent) in enumerate(palettes):
        w, h = [(1200,800),(800,1200),(900,900)][index % 3]
        canvas = Image.new("RGB",(w,h),paper)
        pen = ImageDraw.Draw(canvas)
        pen.ellipse((w*.12,h*.15,w*.72,h*.75),fill=ink)
        pen.polygon([(w*.12,h*.85),(w*.81,h*.26),(w*.81,h*.85)],fill=accent)
        for i in range(6):
            y=int(h*(.13+i*.032))
            pen.line((int(w*.58),y,int(w*.90),y),fill=accent,width=3)
        canvas.save(folder/f"study-{index+1:02}.jpg",quality=92)

if __name__ == "__main__":
    main()
