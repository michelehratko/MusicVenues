"""Batch-render the existing postcard tool without changing index.html."""
import base64
import csv
import json
import re
import subprocess
import tempfile
import threading
import time
import sys
import io
import math
import textwrap
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
ALTERNATE = '--contact-sheet-alternate' in sys.argv
OWNERSHIP_TEN = '--ownership-ten' in sys.argv
OWNERSHIP_FINAL_DATA = '--ownership-final-data' in sys.argv
CONCERT_HALL_SHEET = '--concert-hall-sheet' in sys.argv
MIXED_ARTIST_SHEET = '--mixed-artist-sheet' in sys.argv
OWNERSHIP_SINGLE = '--ownership-single' in sys.argv
CONTRAST_LABELS_FIRST_15 = '--contrast-labels-first-15' in sys.argv
CONTRAST_LABELS_FULL = '--contrast-labels-full' in sys.argv
CONTRAST_LABELS = CONTRAST_LABELS_FIRST_15 or CONTRAST_LABELS_FULL
SPLIT_FINAL_SHEET = (OWNERSHIP_FINAL_DATA or CONTRAST_LABELS_FULL) and '--split-55' in sys.argv
TEXTURE_TRIALS = {
    '--plain-backdrop': ('plain-backdrop', 'plain-backdrop-decorative-gray-textured.jpg', .7),
    '--adobe-stock': ('adobe-stock', 'AdobeStock_2159643531 copy.jpeg', .7),
    '--plain-backdrop-50': ('plain-backdrop-50', 'plain-backdrop-decorative-gray-textured.jpg', .5),
    '--adobe-stock-30': ('adobe-stock-30', 'AdobeStock_2159643531 copy.jpeg', .3),
}
texture_trial = next((variant for flag, variant in TEXTURE_TRIALS.items() if flag in sys.argv), None)
HALFTONE_TRIAL = '--halftone-proof' in sys.argv
CLEAN_PROOF = '--clean-proof' in sys.argv
DISPLACEMENT_PROOF = '--displacement-proof' in sys.argv
ADOBE_DISPLACEMENT = '--adobe-displacement-proof' in sys.argv
OWNERSHIP_LABELS = OWNERSHIP_TEN or OWNERSHIP_FINAL_DATA or OWNERSHIP_SINGLE or CONCERT_HALL_SHEET or MIXED_ARTIST_SHEET or CONTRAST_LABELS
OWNERSHIP = OWNERSHIP_LABELS or '--contact-sheet-ownership' in sys.argv
FULL_PRICE_ARTIST = '--full-price-artist' in sys.argv
PRICE_ARTIST = FULL_PRICE_ARTIST or '--contact-sheet-price-artist' in sys.argv
FINAL_SHEET = OWNERSHIP or PRICE_ARTIST
VERSION = 'V4' if ALTERNATE else 'V3' if '--contact-sheet-v3' in sys.argv else 'V2'
CONTACT_ONLY = not FULL_PRICE_ARTIST and (FINAL_SHEET or ALTERNATE or '--contact-sheet-v2' in sys.argv or '--contact-sheet-v3' in sys.argv)
MAKE_SHEET = (CONTACT_ONLY or FULL_PRICE_ARTIST) and not OWNERSHIP_SINGLE
OUT = ROOT / ('Final Postcards/Contrast Labels Full' if CONTRAST_LABELS_FULL else 'Final Postcards/Contrast Labels First 15' if CONTRAST_LABELS else '11/21' if FULL_PRICE_ARTIST else 'Final Postcards' if FINAL_SHEET else VERSION if CONTACT_ONLY else 'postcards-offset-gradient')
if '--output-dir' in sys.argv:
    OUT = Path(sys.argv[sys.argv.index('--output-dir') + 1]).resolve()
OUT.mkdir(parents=True, exist_ok=True)
rows = list(csv.reader((ROOT / 'data/Venue Research - just open venues + genre.csv').open()))[1:]
types = {'Music Club': 0, 'Nightclub': 1, 'Concert Hall / Theater': 2,
         'Classical Concert Hall': 2, 'Jazz Club': 0, 'Bar / Pub': 3,
         'Arena': 4, 'Cultural Space': 5, 'Cafe / Restaurant': 5, 'Outdoors': 6}
genres = re.findall(r"\['([^']+)', '#[0-9a-fA-F]{6}'\]",
                    (ROOT / 'index.html').read_text().split('const GENRES = [', 1)[1].split('];', 1)[0])
venues = []
for i, r in enumerate(rows):
    if not r[0].strip():
        continue
    notes = []
    def number(value, default, label):
        nums = re.findall(r'\d+(?:\.\d+)?', value.replace(',', ''))
        if not nums:
            notes.append(f'{label}: default {default}')
            return default
        return sum(map(float, nums)) / len(nums)
    cap = number(r[5], 300, 'capacity')
    years = number(r[11], 2026 - int(r[4]) if r[4].isdigit() else 40, 'years open')
    price = 0 if r[14].lower() == 'free' else 10 if r[14] == '<20' else number(r[14], 30, 'ticket price')
    addr = r[2].strip().rstrip(',')
    # The layout has three address slots; preserve all words in the last slot.
    words = addr.split()
    if len(words) > 3:
        addr = ' '.join(words[:2]) + ' ' + '\u00a0'.join(words[2:])
    if not addr:
        notes.append('address missing in source; address slots left blank')
    gs = [genres.index(g.strip().lower()) for g in r[6].split(',') if g.strip().lower() in genres]
    if not gs:
        notes.append('no recognized genre; using the renderer default')
    filename = f'{i+1:03d}-' + re.sub(r'[^a-z0-9]+', '-', r[0].lower()).strip('-') + '.png'
    venues.append(dict(name=r[0].strip(), addr=addr, hood=r[3].strip(), years=years,
        cap=cap, ticketPrice=price, type=types.get(r[1], 0), genres=gs,
        artistType=r[18].strip().lower() if r[18].strip().lower() in ['local','touring'] else 'mixed',
        ownership={'yes': 'independent', 'no': 'corporate'}.get(r[13].strip().lower(), ''),
        filename=filename, notes=notes, source_address=r[2]))

if FINAL_SHEET:
    final_types = {'Music Club': 0, 'Night Club': 1, 'Concert Hall / Theater': 2,
                   'Bar / Pub': 3, 'Arena': 4, 'Third Space': 5, 'Outdoors': 6,
                   'Restaurant / Cafe': 13}
    final_pack = {'spread out': 0, 'spread out (one word per slot)': 0, 'balanced': 1,
                  'fit more words per line': 2, 'split words across containers': 3, 'split words': 3,
                  'spread out or split': 0, 'spread out or fit more words per line': 0}
    venues = []
    final_data = ROOT / 'data/Venue Final Content - Final Data (1).csv'
    if not final_data.exists():
        final_data = ROOT / 'data/Venue Final Content - Final Data (2).csv'
    with final_data.open(newline='') as source:
        for i, row in enumerate(csv.DictReader(source), 1):
            name = row['Name'].strip()
            if not name:
                continue
            prices = re.findall(r'\d+', row['Price'])
            price = (0 if row['Price'] == 'Free' else 10 if row['Price'].startswith('<') else
                     sum(map(int, prices)) / len(prices))
            words = row['Address'].strip().split()
            address = ' '.join([*words[:2], '\u00a0'.join(words[2:])]).strip()
            genre_ids = [genres.index(g)
                         for g in (value.strip().lower() for value in row['Genres'].split(','))
                         if g in genres]
            packing = row['Line packing'].strip().lower()
            split_count = re.fullmatch(r'split words across containers - (\d+) containers', packing)
            # Named custom layouts are already handled by the renderer's name splitter.
            pack = 3 if split_count else 0 if packing.startswith('custom') else final_pack[packing]
            venues.append(dict(name=name, addr=address, hood=row['Location'].strip(),
                years=int(row['Years']), cap=int(re.sub(r'[^0-9]', '', row['Capacity'])),
                ticketPrice=price, type=final_types[row['Type '].strip()],
                genres=list(dict.fromkeys(genre_ids)), artistType=row['Artists'].strip().lower(),
                ownership=row['Owner'].strip().lower(),
                venueStatus=row['Status'].strip(),
                pack=pack, splitContainers=int(split_count[1]) if split_count else 0,
                bottomLabels=OWNERSHIP_LABELS,
                latitude=float(row['Latitude']) if row['Latitude'].strip() else None,
                longitude=float(row['Longitude']) if row['Longitude'].strip() else None,
                filename=f'{i:03d}-' + re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-') + '.png'))

if CONCERT_HALL_SHEET:
    venues = [venue for venue in venues if venue['type'] == final_types['Concert Hall / Theater']]
elif MIXED_ARTIST_SHEET:
    venues = [venue for venue in venues if venue['artistType'] == 'mixed']
elif CONTRAST_LABELS:
    venues = [dict(venue, bottomLabels=True, bottomLabelOffset=12,
                   contrastBottomLabels=True)
              for venue in (venues if CONTRAST_LABELS_FULL else venues[:15])]
elif OWNERSHIP_TEN:
    names = [
        'Outside Lands Festival', 'Portola Music Festival', 'Bill Graham Civic Auditorium',
        'Oracle Park', 'Chase Center', 'The Plough and Stars', 'The Depot', 'El Rio',
        'Comstock Saloon', 'Local Edition',
    ]
    by_name = {venue['name']: venue for venue in venues}
    venues = [dict(by_name[name], bottomLabels=True) for name in names]
elif OWNERSHIP_SINGLE:
    if '--venue' in sys.argv:
        selected_name = sys.argv[sys.argv.index('--venue') + 1].casefold()
        venues = [venue for venue in venues if venue['name'].casefold() == selected_name]
        if len(venues) != 1:
            raise ValueError(f'Expected one venue matching {selected_name!r}')
    else:
        venues = venues[:1]
    if texture_trial:
        filename = venues[0]['filename']
        venues[0]['filename'] = f"{filename.removesuffix('.png')}-{texture_trial[0]}.png"
    elif HALFTONE_TRIAL:
        filename = venues[0]['filename']
        venues[0].update(filename=f"{filename.removesuffix('.png')}-halftone.png", grain=72)
    elif CLEAN_PROOF:
        filename = venues[0]['filename']
        venues[0].update(filename=f"{filename.removesuffix('.png')}-clean.png", grain=0)
    elif DISPLACEMENT_PROOF or ADOBE_DISPLACEMENT:
        filename = venues[0]['filename']
        suffix = 'adobe-displacement-1' if ADOBE_DISPLACEMENT else 'displacement'
        venues[0]['filename'] = f"{filename.removesuffix('.png')}-{suffix}.png"

batch = r"""
(async () => {
try {
  DF = opentype.parse(await (await fetch('/fonts/manicotti-regular-testing.otf')).arrayBuffer());
  await postcardTextureReady;
  const venues = await (await fetch('/batch-data')).json();
  const nameSlots = {};
  for (const venue of venues) {
    S = {...DEF, contrastBottomLabels:false, ...venue, colorStyle:'offsetGradient', vectorOutlines:true};
    if (venue.contrastBottomLabels) {
      // Keep the label layout active while hiding only its ink, so the sampled
      // background uses the exact geometry of the final postcard.
      S.sampledBottomLabelColor = 'transparent';
      const backgroundBlob = new Blob([
        build(false, {width: POSTCARD_WIDTH, height: POSTCARD_HEIGHT})
      ], {type:'image/svg+xml'});
      const backgroundUrl = URL.createObjectURL(backgroundBlob);
      const backgroundImage = new Image();
      await new Promise((resolve, reject) => {
        backgroundImage.onload = resolve;
        backgroundImage.onerror = reject;
        backgroundImage.src = backgroundUrl;
      });
      const sampleCanvas = document.createElement('canvas');
      sampleCanvas.width = POSTCARD_WIDTH;
      sampleCanvas.height = POSTCARD_HEIGHT;
      const sampleContext = sampleCanvas.getContext('2d');
      sampleContext.drawImage(backgroundImage, 0, 0);
      URL.revokeObjectURL(backgroundUrl);
      const pixels = sampleContext.getImageData(300, 1716, 600, 40).data;
      const average = [0, 0, 0];
      for (let i = 0; i < pixels.length; i += 4) {
        average[0] += pixels[i];
        average[1] += pixels[i + 1];
        average[2] += pixels[i + 2];
      }
      const pixelCount = pixels.length / 4;
      const channel = value => {
        value /= 255;
        return value <= .04045 ? value / 12.92 : ((value + .055) / 1.055) ** 2.4;
      };
      const luminance = rgb => .2126 * channel(rgb[0]) + .7152 * channel(rgb[1]) + .0722 * channel(rgb[2]);
      const backgroundLuminance = luminance(average.map(value => value / pixelCount));
      const genrePalette = (S.genres.length ? S.genres : [3]).map(index => GENRES[index][1]);
      const contrast = color => {
        const rgb = color.match(/[0-9a-f]{2}/gi).map(value => parseInt(value, 16));
        const colorLuminance = luminance(rgb);
        return (Math.max(backgroundLuminance, colorLuminance) + .05) /
          (Math.min(backgroundLuminance, colorLuminance) + .05);
      };
      const backgroundRgb = average.map(value => value / pixelCount);
      const colorDistance = color => color.match(/[0-9a-f]{2}/gi)
        .map(value => parseInt(value, 16))
        .reduce((distance, value, index) => distance + (value - backgroundRgb[index]) ** 2, 0);
      const highestContrastGenre = genrePalette.reduce((best, color) => {
        const difference = contrast(color) - contrast(best);
        return difference > .1 || Math.abs(difference) <= .1 &&
          colorDistance(color) > colorDistance(best) ? color : best;
      });
      S.sampledBottomLabelColor = genrePalette.length === 1 ||
        genrePalette.length === 2 && contrast(highestContrastGenre) < 1.5 ?
        '#fff' : highestContrastGenre;
    }
    const point = neighborhoodIndex.get(normalizeNeighborhood(S.hood));
    S.latitude = venue.latitude ?? point?.latitude ?? null;
    S.longitude = venue.longitude ?? point?.longitude ?? null;
    nameSlots[venue.filename] = venueNameSlots(activeGrid());
    const svg = build(false, {width: POSTCARD_WIDTH, height: POSTCARD_HEIGHT});
    const blob = new Blob([svg], {type:'image/svg+xml'});
    const url = URL.createObjectURL(blob);
    const im = new Image();
    await new Promise((resolve,reject) => { im.onload=resolve; im.onerror=reject; im.src=url; });
    const canvas = document.createElement('canvas'); canvas.width = POSTCARD_WIDTH; canvas.height = POSTCARD_HEIGHT;
    canvas.getContext('2d').drawImage(im, 0, 0);
    URL.revokeObjectURL(url);
    const png = await new Promise(resolve => canvas.toBlob(resolve,'image/png'));
    const response = await fetch('/save/'+venue.filename,{method:'POST',body:png});
    if (!response.ok) throw Error('Save failed: '+venue.filename);
  }
  await fetch('/done',{method:'POST',body:JSON.stringify(nameSlots)});
} catch(e) { await fetch('/error',{method:'POST',body:String(e.stack || e)}); }
})();
"""
if PRICE_ARTIST:
    batch = batch.replace("colorStyle:'offsetGradient'", "colorStyle:'offsetPriceArtistFill'")
elif OWNERSHIP:
    batch = batch.replace("colorStyle:'offsetGradient'", "colorStyle:'offsetOwnershipRounding'")
    if OWNERSHIP_LABELS:
        batch = batch.replace("  const venues = await", """  bottomLabelFont = opentype.parse(
    await (await fetch('/fonts/ABC%20ROM/ABCROMTrial-Regular.otf')).arrayBuffer());
  const venues = await""")
elif ALTERNATE:
    batch = batch.replace("colorStyle:'offsetGradient'", "colorStyle:'offsetGradientSeparate'")
# Keep all address words: split only ordinary spaces in the renderer.
html = (ROOT / 'index.html').read_text().replace('https://cdnjs.cloudflare.com/ajax/libs/opentype.js/1.3.4/opentype.min.js', '/opentype.js')
html = html.replace("S.addr.trim().toUpperCase().split(/\\s+/)", "S.addr.trim().toUpperCase().split(/ +/)")
if texture_trial or HALFTONE_TRIAL or CLEAN_PROOF or DISPLACEMENT_PROOF or ADOBE_DISPLACEMENT:
    batch = batch.replace('  await postcardTextureReady;', "  await postcardTextureReady;\n  whiteTexture = '';")
if texture_trial:
    html = html.replace('opacity="0.6" style="mix-blend-mode:screen"',
                        f'opacity="{texture_trial[2]}" style="mix-blend-mode:screen"')
    texture_url = json.dumps('/images/' + quote(texture_trial[1]))
    batch = batch.replace('  const nameSlots = {};', """  const textureResponse = await fetch(TEXTURE_URL);
  if (!textureResponse.ok) throw Error('Could not load texture');
  const texture = await textureResponse.blob();
  postcardTexture = await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = reject;
    reader.readAsDataURL(texture);
  });
  const nameSlots = {};""".replace('TEXTURE_URL', texture_url))
elif HALFTONE_TRIAL or CLEAN_PROOF:
    batch = batch.replace('  const nameSlots = {};', """  postcardTexture = '';
  const nameSlots = {};""")
if HALFTONE_TRIAL and not texture_trial:
    batch = batch.replace('    const svg = build(false, {width: POSTCARD_WIDTH, height: POSTCARD_HEIGHT});', """    const svg = build(false, {width: POSTCARD_WIDTH, height: POSTCARD_HEIGHT}).replace('</svg>', `
      <defs>
        <pattern id="proof-halftone" width="4" height="4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
          <circle cx="2" cy="2" r=".65" fill="black"/>
        </pattern>
      </defs>
      <rect width="1200" height="${POSTCARD_HEIGHT}" fill="url(#proof-halftone)" opacity=".12" style="mix-blend-mode:multiply"/>
    </svg>`);""")
if DISPLACEMENT_PROOF or ADOBE_DISPLACEMENT:
    from PIL import Image, ImageOps, ImageStat

    map_filename = 'AdobeStock_2159643531 copy.jpeg' if ADOBE_DISPLACEMENT else 'texture white.jpg'
    displacement_scale = 18 if ADOBE_DISPLACEMENT else 36
    with Image.open(ROOT / 'images' / map_filename) as source:
        gray = ImageOps.fit(source.convert('L'), (1200, 1800), Image.Resampling.LANCZOS)
    midpoint = ImageStat.Stat(gray).mean[0]
    # SVG uses a single displacement scale. Encode X in red at 2/3 of Y in green.
    red = gray.point(lambda value: round(127.5 + (value - midpoint) * 2 / 3))
    green = gray.point(lambda value: round(127.5 + value - midpoint))
    encoded_map = io.BytesIO()
    Image.merge('RGB', (red, green, gray)).save(encoded_map, format='PNG')
    map_url = 'data:image/png;base64,' + base64.b64encode(encoded_map.getvalue()).decode('ascii')
    batch = batch.replace('    const svg = build(false, {width: POSTCARD_WIDTH, height: POSTCARD_HEIGHT});', """    const svg = build(false, {width: POSTCARD_WIDTH, height: POSTCARD_HEIGHT})
      .replace('<defs>', `<defs>
        <filter id="proof-displacement" filterUnits="userSpaceOnUse" x="0" y="0" width="1200" height="1800" color-interpolation-filters="sRGB">
          <feImage href="MAP_URL" x="0" y="0" width="1200" height="1800" result="paper"/>
          <feDisplacementMap in="SourceGraphic" in2="paper" scale="DISPLACEMENT_SCALE" xChannelSelector="R" yChannelSelector="G"/>
        </filter>`)
      .replace('id="proof-artwork"', 'filter="url(#proof-displacement)"');"""
                          .replace('DISPLACEMENT_SCALE', str(displacement_scale)).replace('MAP_URL', map_url))
    html = html.replace('    <g>\n    ${hasOffset ||', '    <g id="proof-artwork">\n    ${hasOffset ||', 1)
html = html.replace('</body>', '<script>' + batch + '</script></body>')
finished = threading.Event()
errors = []
received = set()
if MAKE_SHEET or OWNERSHIP_SINGLE:
    from PIL import Image, ImageDraw, ImageFont
if MAKE_SHEET:
    columns, thumb_w, thumb_h, cell_w, cell_h = (11 if FINAL_SHEET else 7), 300, 458, 320, 513
    if CONTRAST_LABELS_FIRST_15:
        columns = 5
    elif CONCERT_HALL_SHEET:
        columns = 5
    elif MIXED_ARTIST_SHEET:
        columns = 6
    left, top = 20, 90
    if OWNERSHIP_TEN:
        columns, thumb_w, thumb_h, cell_w, cell_h = 5, 302, 461, 322, 517
        left, top = 16, 80
    page_size = 55 if SPLIT_FINAL_SHEET else len(venues)
    sheets = []
    label_font = ImageFont.truetype('/System/Library/Fonts/Helvetica.ttc', 16)
    title_font = ImageFont.truetype('/System/Library/Fonts/Helvetica.ttc', 26)
    style_label = ('Highest-contrast genre-color lower labels / 12 px lower' if CONTRAST_LABELS else
                   'Price rounding + artist type fill' if PRICE_ARTIST else
                   'Ownership rounding + artist type fill' if OWNERSHIP else
                   'Offset outlines + separate type color' if ALTERNATE else
                   'Offset outlines + gradient background / Revised genre palette')
    for start in range(0, len(venues), page_size):
        count = min(page_size, len(venues) - start)
        size = (1620, 1100) if OWNERSHIP_TEN else (columns * cell_w + 20, math.ceil(count / columns) * cell_h + 90)
        sheet = Image.new('RGB', size, '#f4f1e9')
        sheet_draw = ImageDraw.Draw(sheet)
        title = 'SAN FRANCISCO CONCERT HALLS / THEATERS' if CONCERT_HALL_SHEET else 'SAN FRANCISCO MUSIC VENUES'
        if MIXED_ARTIST_SHEET:
            title += ' / MIXED ARTISTS'
        sheet_draw.text((20, 18), title + ('' if FINAL_SHEET else ' / ' + VERSION), fill='#202020', font=title_font)
        range_label = f' / Venues {start + 1:02d}–{start + count:02d}' if SPLIT_FINAL_SHEET else ''
        sheet_draw.text((20, 52), f'{count} postcards / {style_label}{range_label}', fill='#404040', font=label_font)
        sheets.append((sheet, sheet_draw))
class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)
    def log_message(self, *args):
        pass
    def do_GET(self):
        payload = html.encode() if self.path == '/batch' else json.dumps(venues).encode() if self.path == '/batch-data' else (ROOT / 'scripts/vendor/opentype.min.js').read_bytes() if self.path == '/opentype.js' else None
        if payload is None:
            return super().do_GET()
        self.send_response(200); self.end_headers(); self.wfile.write(payload)
    def do_POST(self):
        payload = self.rfile.read(int(self.headers['Content-Length']))
        if self.path.startswith('/save/'):
            name = self.path.removeprefix('/save/')
            assert name in {v['filename'] for v in venues}
            if MAKE_SHEET:
                index = next(i for i, v in enumerate(venues) if v['filename'] == name)
                with Image.open(io.BytesIO(payload)) as card:
                    assert card.size == (1200, 1830)
                    thumbnail = card.convert('RGB').resize((thumb_w, thumb_h), Image.Resampling.LANCZOS)
                    if FULL_PRICE_ARTIST or OWNERSHIP_TEN:
                        card.save(OUT / name, dpi=(300, 300))
                page, position = divmod(index, page_size)
                sheet, sheet_draw = sheets[page]
                x, y = left + position % columns * cell_w, top + position // columns * cell_h
                sheet.paste(thumbnail, (x, y))
                label = f"{index + 1:02d}  {venues[index]['name']}"
                sheet_draw.text((x, y + thumb_h + 6), '\n'.join(textwrap.wrap(label, width=34)), fill='#202020', font=label_font)
            elif OWNERSHIP_SINGLE:
                with Image.open(io.BytesIO(payload)) as card:
                    assert card.size == (1200, 1830)
                    card.save(OUT / name, dpi=(300, 300))
            else:
                (OUT / name).write_bytes(payload)
            received.add(name)
            print(name, flush=True)
        elif self.path == '/error':
            errors.append(payload.decode()); finished.set()
        elif self.path == '/done':
            name_slots = json.loads(payload)
            for venue in venues:
                venue['nameSlots'] = name_slots[venue['filename']]
            finished.set()
        self.send_response(200); self.end_headers()

server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
with tempfile.TemporaryDirectory(prefix='postcard-chrome-') as profile:
    log = (Path(tempfile.gettempdir()) / 'postcard-v2-render.log' if MAKE_SHEET or OWNERSHIP_SINGLE else OUT / 'render.log').open('w')
    process = subprocess.Popen(['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
        '--headless', '--no-sandbox', '--disable-gpu', '--no-first-run',
        '--disable-background-networking', '--user-data-dir='+profile,
        f'http://127.0.0.1:{server.server_port}/batch'], stdout=log, stderr=log)
    try:
        if not finished.wait(1200):
            raise RuntimeError('Batch timed out; see render.log')
        if errors:
            raise RuntimeError(errors[0])
    finally:
        process.terminate(); process.wait(timeout=20); server.shutdown(); log.close()
assert len(received) == len(venues), 'Missing venue renders'
if OWNERSHIP_SINGLE:
    sys.exit(0)
if MAKE_SHEET:
    filename = ('contact-sheet-all-110-contrast-lower-labels.png' if CONTRAST_LABELS_FULL else
                'contact-sheet-first-15-contrast-lower-labels.png' if CONTRAST_LABELS else
                'san-francisco-concert-halls-contact-sheet.png' if CONCERT_HALL_SHEET else
                'san-francisco-mixed-artists-contact-sheet.png' if MIXED_ARTIST_SHEET else
                'san-francisco-10-venue-contact-sheet.png' if OWNERSHIP_TEN else
                'san-francisco-final-data-1-contact-sheet.png' if OWNERSHIP_FINAL_DATA else
                'contact-sheet-price-rounding-artist-fill.png' if PRICE_ARTIST else
                'contact-sheet-ownership-rounding-artist-fill-palette-6.png' if OWNERSHIP else
                'contact-sheet.png')
    for page, (sheet, _) in enumerate(sheets, 1):
        output = f'{filename.removesuffix(".png")}-{page}.png' if SPLIT_FINAL_SHEET else filename
        sheet.save(OUT / output, dpi=(300, 300))
        print(f'Saved {output}', flush=True)
    print(f'Rendered {len(received)} venues to {OUT}', flush=True)
    if CONTACT_ONLY:
        sys.exit(0)
(OUT / 'manifest.json').write_text(json.dumps(venues, indent=2, ensure_ascii=False))
if FULL_PRICE_ARTIST:
    print(f'Exported {len(venues)} postcards to {OUT}')
    sys.exit(0)
(OUT / 'README.txt').write_text('98 venue postcards, 1200 x 1830 pixels (4 x 6.1 inches at 300 ppi).\nStyle: Offset outlines + gradient background; existing tool defaults and licensed local font.\nTicket ranges use midpoints; <20 uses $10; Free uses $0.\nMissing capacity uses 300, missing years open uses 40, missing price uses $30.\nMissing addresses are left blank; no external venue information was added.\nSee manifest.json for exact per-card inputs and defaults.\n')
print(f'Exported {len(venues)} postcards to {OUT}')
