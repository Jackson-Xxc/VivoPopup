"""Export the generated PNG into the Windows multi-resolution ICO format."""
from pathlib import Path
from PIL import Image

icon_dir = Path(__file__).resolve().parents[1] / 'assets' / 'app-icon'
with Image.open(icon_dir / 'vivopopup.png') as source:
    image = source.convert('RGBA')
    image.save(icon_dir / 'vivopopup.ico', format='ICO',
               sizes=[(size, size) for size in (16, 20, 24, 32, 40, 48, 64, 128, 256)])
with Image.open(icon_dir / 'vivopopup.ico') as result:
    print('Icon sizes:', sorted(result.ico.sizes()))
    print('Source alpha range:', image.getchannel('A').getextrema())
