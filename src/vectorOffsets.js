/* Vector polygon offsets. Clipper's license is retained in clipper.js. */
(() => {
  const scale = 100;
  const outlineCache = new Map();
  const multiply = (a, b) => [
    a[0]*b[0]+a[2]*b[1], a[1]*b[0]+a[3]*b[1],
    a[0]*b[2]+a[2]*b[3], a[1]*b[2]+a[3]*b[3],
    a[0]*b[4]+a[2]*b[5]+a[4], a[1]*b[4]+a[3]*b[5]+a[5]
  ];
  function transform(value) {
    let result = [1,0,0,1,0,0];
    for (const match of (value || '').matchAll(/([a-zA-Z]+)\(([^)]*)\)/g)) {
      const v = match[2].trim().split(/[\s,]+/).map(Number);
      let m;
      if (match[1] === 'matrix') m = v;
      else if (match[1] === 'translate') m = [1,0,0,1,v[0],v[1] || 0];
      else if (match[1] === 'scale') m = [v[0],0,0,v[1] ?? v[0],0,0];
      else if (match[1] === 'rotate') {
        const angle = v[0]*Math.PI/180, c = Math.cos(angle), s = Math.sin(angle);
        const x = v[1] || 0, y = v[2] || 0;
        m = [c,s,-s,c,x-c*x+s*y,y-s*x-c*y];
      } else throw Error('Unsupported outline transform: ' + match[1]);
      result = multiply(result, m);
    }
    return result;
  }
  function polygon(points, matrix) {
    return points.map(([x,y]) => ({
      X: Math.round((matrix[0]*x+matrix[2]*y+matrix[4])*scale),
      Y: Math.round((matrix[1]*x+matrix[3]*y+matrix[5])*scale)
    }));
  }
  function combine(subject, clip, type) {
    if (!subject.length) return [];
    if (clip && !clip.length) return [];
    const c = new ClipperLib.Clipper(), result = [];
    c.StrictlySimple = true;
    c.AddPaths(subject, ClipperLib.PolyType.ptSubject, true);
    if (clip) c.AddPaths(clip, ClipperLib.PolyType.ptClip, true);
    c.Execute(type, result, ClipperLib.PolyFillType.pftNonZero, ClipperLib.PolyFillType.pftNonZero);
    return result;
  }
  function pathPolygons(d, matrix) {
    const tokens = d.match(/[MLHVZ]|[-+]?(?:\d*\.\d+|\d+\.?\d*)(?:e[-+]?\d+)?/gi) || [];
    let command, x = 0, y = 0, points = [], result = [];
    const finish = () => { if (points.length >= 3) result.push(polygon(points, matrix)); points = []; };
    for (let i = 0; i < tokens.length;) {
      if (/^[a-z]$/i.test(tokens[i])) {
        command = tokens[i++];
        if (command === 'Z') { finish(); continue; }
        if (command === 'M') finish();
      }
      if (command === 'M' || command === 'L') {
        x = Number(tokens[i++]); y = Number(tokens[i++]); command = 'L';
      } else if (command === 'H') x = Number(tokens[i++]);
      else if (command === 'V') y = Number(tokens[i++]);
      else throw Error('Expected polygon outline, got ' + command);
      points.push([x,y]);
    }
    finish();
    return result;
  }
  function simplifySmallPocket(path) {
    // Positive contours describe the surrounding artwork. Only enclosed,
    // small negative-space pockets get extra anchor reduction.
    const area = ClipperLib.Clipper.Area(path);
    if (area >= 0) return [path];
    const xs = path.map(p => p.X), ys = path.map(p => p.Y),
      width = (Math.max(...xs)-Math.min(...xs))/scale,
      height = (Math.max(...ys)-Math.min(...ys))/scale,
      size = Math.abs(area)/(scale*scale);
    if (size > 3600 && !(Math.min(width,height) <= 24 && size <= 24000)) return [path];
    // Remove redundant/near-collinear anchors without an inset/outset pass.
    // Do this once on the shared source, so ink and gap offsets retain the
    // same three-unit separation instead of independently changing pockets.
    const cleaned = ClipperLib.Clipper.CleanPolygon(path, .18*scale);
    return [cleaned.length >= 3 ? cleaned : path];
  }
  // Resolve transformed glyphs, repeated slices and their clip paths into one
  // polygon union before offsetting, so overlaps cannot leave internal seams.
  function silhouette(markup) {
    const root = new DOMParser().parseFromString(
      `<svg xmlns="http://www.w3.org/2000/svg">${markup}</svg>`, 'image/svg+xml').documentElement;
    const ids = new Map([...root.querySelectorAll('[id]')].map(node => [node.id, node]));
    function visit(node, parent, depth = 0) {
      if (depth > 20) throw Error('Recursive outline reference');
      const matrix = multiply(parent, transform(node.getAttribute('transform')));
      let paths = [];
      if (node.localName === 'path') paths = pathPolygons(node.getAttribute('d'), matrix);
      else if (node.localName === 'rect') {
        const n = attr => Number(node.getAttribute(attr) || 0);
        const x = n('x'), y = n('y'), w = n('width'), h = n('height');
        paths = [polygon([[x,y],[x+w,y],[x+w,y+h],[x,y+h]], matrix)];
      } else if (node.localName === 'use') {
        const target = ids.get((node.getAttribute('href') || '').slice(1));
        if (!target) throw Error('Missing outline reference');
        paths = visit(target, matrix, depth+1);
      } else if (['g','svg','clipPath'].includes(node.localName)) {
        for (const child of node.children) paths.push(...visit(child, matrix, depth+1));
      } else if (node.localName !== 'defs') throw Error('Outline needs a loaded vector font');
      // Normalize each glyph's winding independently before combining it with
      // neighboring glyphs. Preserve counter contours as holes.
      if (node.localName === 'path') paths = combine(paths, null, ClipperLib.ClipType.ctUnion);
      const clipId = /url\(#([^)]*)\)/.exec(node.getAttribute('clip-path') || '');
      if (clipId) {
        const target = ids.get(clipId[1]);
        if (!target) throw Error('Missing outline clip');
        paths = combine(paths, visit(target, matrix, depth+1), ClipperLib.ClipType.ctIntersection);
      }
      return paths;
    }
    return combine(visit(root, [1,0,0,1,0,0]), null, ClipperLib.ClipType.ctUnion);
  }
  // Replace only actual corners with tangent circular fillets. Keep sampled
  // font curves and all straight edges outside the fillet exactly in place.
  function roundCorners(path, radius, preserveCorner = () => false) {
    if (radius <= 0) return path;
    return path.flatMap((p, i) => {
      if (preserveCorner(p)) return [p];
      const a = path[(i+path.length-1)%path.length], b = path[(i+1)%path.length],
        incoming = Math.hypot(p.X-a.X, p.Y-a.Y), outgoing = Math.hypot(b.X-p.X, b.Y-p.Y);
      if (!incoming || !outgoing) return [p];
      const ux = (p.X-a.X)/incoming, uy = (p.Y-a.Y)/incoming,
        vx = (b.X-p.X)/outgoing, vy = (b.Y-p.Y)/outgoing,
        turn = Math.atan2(ux*vy-uy*vx, ux*vx+uy*vy), angle = Math.abs(turn);
      // Small turns belong to the existing curves, rather than sharp corners.
      if (angle < Math.PI/9 || angle > Math.PI-1e-6) return [p];
      const tangent = Math.tan(angle/2),
        distance = Math.min(radius*scale*tangent, incoming*.45, outgoing*.45),
        actualRadius = distance/tangent, sign = Math.sign(turn),
        start = {X:p.X-ux*distance, Y:p.Y-uy*distance},
        end = {X:p.X+vx*distance, Y:p.Y+vy*distance},
        center = {X:start.X-uy*actualRadius*sign, Y:start.Y+ux*actualRadius*sign},
        startAngle = Math.atan2(start.Y-center.Y, start.X-center.X),
        steps = Math.max(2, Math.ceil(angle*Math.sqrt(actualRadius/(.1*scale))));
      return Array.from({length:steps+1}, (_, j) => {
        if (j === 0) return start;
        if (j === steps) return end;
        const t = startAngle + turn*j/steps;
        return {X:Math.round(center.X+actualRadius*Math.cos(t)),
          Y:Math.round(center.Y+actualRadius*Math.sin(t))};
      });
    });
  }
  function joinWaveSeam(paths, [centerX, baseline], distance = 0) {
    const reach = 24 + .65 * distance, depth = 36 + .35 * distance;
    // Offset the acute tip along the bisector of the two Concert Hall arches.
    const archSlope = 4 * 70 / 510;
    const bottom = baseline + distance * Math.hypot(1, archSlope);
    const bottomAt = x => {
      let lowest = -Infinity;
      for (const path of paths) {
        for (let i = 0; i < path.length; i++) {
          const a = path[i], b = path[(i + 1) % path.length];
          // Ink is above a right-to-left edge, including inside the frame opening.
          if (b.X <= x && x < a.X) {
            const y = (a.Y + (b.Y - a.Y) * (x - a.X) / (b.X - a.X)) / scale;
            if (y >= bottom - depth && y <= bottom + .01) lowest = Math.max(lowest, y);
          }
        }
      }
      return lowest;
    };
    const left = centerX - reach, right = centerX + reach;
    const leftBottom = bottomAt(left * scale), rightBottom = bottomAt(right * scale);
    if (!Number.isFinite(leftBottom) || !Number.isFinite(rightBottom)) return paths;
    // Replace the lower seam contour so neither letter can leave a second tip.
    const tip = [[left, leftBottom], [centerX, bottom], [right, rightBottom]];
    const matrix = [1,0,0,1,0,0];
    const bridge = polygon([[left, bottom - depth], [right, bottom - depth], ...tip.slice().reverse()], matrix);
    const excess = polygon([...tip, [right, bottom + depth], [left, bottom + depth]], matrix);
    const joined = combine([...paths, bridge], null, ClipperLib.ClipType.ctUnion);
    return combine(joined, [excess], ClipperLib.ClipType.ctDifference);
  }
  window.vectorOffsetPaths = (markup, radii, corners = 'auto', radius = 8, squareFrame = null, frameJoin = null, waveSeam = null, minimumPocketArea = 0) => {
    if (typeof ClipperLib === 'undefined') throw Error('Vector offset library did not load');
    const key = corners + ':' + radius + ':' + squareFrame + ':' + frameJoin + ':' + waveSeam + ':' + minimumPocketArea + ':' + markup;
    const isWaveTip = (point, distance = 0) => {
      if (!waveSeam) return false;
      const [x, y] = waveSeam;
      return Math.abs(point.X / scale - x) <= .12 + distance * .25 &&
        point.Y / scale >= y + distance - .12 &&
        point.Y / scale <= y + distance * 1.8 + .12;
    };
    const isFrameCorner = (point, distance = 0) => {
      if (!squareFrame) return false;
      const [outer, inner] = squareFrame;
      const matches = ([left, top, right, bottom], outset) =>
        [left - outset, right + outset].some(x => Math.abs(point.X - x*scale) <= 1) &&
        [top - outset, bottom + outset].some(y => Math.abs(point.Y - y*scale) <= 1);
      // Offset ink expands past the outer edge and contracts the inner opening.
      return matches(outer, distance) || matches(inner, -distance);
    };
    const isJoinPocket = (path, distance = 0) => {
      if (!frameJoin) return false;
      const [x, y, w, h, reach] = frameJoin;
      const area = ClipperLib.Clipper.Area(path);
      if (area >= 0 || -area > 2 * reach * reach * scale * scale) return false;
      const left = (x + distance) * scale, right = (x + w - distance) * scale,
        top = (y + distance) * scale, bottom = (y + h - distance) * scale,
        tolerance = 2 * reach * scale;
      return path.some(p => Math.min(Math.abs(p.X-left), Math.abs(p.X-right),
        Math.abs(p.Y-top), Math.abs(p.Y-bottom)) <= tolerance);
    };
    let cached = outlineCache.get(key);
    if (!cached) {
      // Remove almost coincident vertices and sub-unit slice teeth after all
      // transforms/clips. Cleaning glyphs before slicing cannot catch those.
      const paths = combine(ClipperLib.Clipper.CleanPolygons(silhouette(markup), .12*scale),
        null, ClipperLib.ClipType.ctUnion);
      let pathsToOffset = combine(paths.flatMap(simplifySmallPocket), null, ClipperLib.ClipType.ctUnion);
      if (waveSeam) pathsToOffset = joinWaveSeam(pathsToOffset, waveSeam);
      if (frameJoin) {
        const [x, y, w, h, reach] = frameJoin;
        const rect = (l, t, r, b) => polygon([[l,t],[r,t],[r,b],[l,b]], [1,0,0,1,0,0]);
        const inset = reach * 2;
        const band = [rect(x,y,x+w,y+h), rect(x+inset,y+inset,x+w-inset,y+h-inset).reverse()];
        const close = new ClipperLib.ClipperOffset(2);
        const expanded = [], closed = [];
        close.AddPaths(pathsToOffset, ClipperLib.JoinType.jtMiter, ClipperLib.EndType.etClosedPolygon);
        close.Execute(expanded, reach * scale);
        close.Clear();
        close.AddPaths(expanded, ClipperLib.JoinType.jtMiter, ClipperLib.EndType.etClosedPolygon);
        close.Execute(closed, -reach * scale);
        const joins = combine(closed, band, ClipperLib.ClipType.ctIntersection);
        pathsToOffset = combine([...pathsToOffset, ...joins], null, ClipperLib.ClipType.ctUnion)
          .filter(path => !isJoinPocket(path));
      }
      // Round the source anchors once. All repetitions then follow the same
      // letter contour, rather than independently changing each offset layer.
      if (corners === 'round' && radius > 0) {
        pathsToOffset = combine(pathsToOffset.map(path => roundCorners(path, radius,
          point => isFrameCorner(point) || isWaveTip(point))),
          null, ClipperLib.ClipType.ctUnion);
      }
      // A mixed-artist postcard uses both the full silhouette and the address.
      if (outlineCache.size === 2) outlineCache.delete(outlineCache.keys().next().value);
      cached = {paths: pathsToOffset, offsets: new Map()};
      outlineCache.set(key, cached);
    }
    // Use round joins along sampled curves and at tiny slice teeth. Only a
    // clear corner between substantial edges gets a bounded sharp miter.
    // Override this instance only; the vendored Clipper library stays intact.
    const offset = new ClipperLib.ClipperOffset(2, .06*scale);
    const offsetPoint = offset.OffsetPoint;
    offset.OffsetPoint = function(j, k) {
      const points = this.m_srcPoly, p = points[j],
        before = points[(j+points.length-1)%points.length], after = points[(j+1)%points.length],
        ax = p.X-before.X, ay = p.Y-before.Y, bx = after.X-p.X, by = after.Y-p.Y,
        incoming = Math.hypot(ax,ay), outgoing = Math.hypot(bx,by),
        cosine = (ax*bx+ay*by)/(incoming*outgoing || 1);
      // Keep the original selective joins: smooth curves and tight tips,
      // with sharp corners only on clear, substantial edges.
      const sharp = isFrameCorner(p) || isWaveTip(p) || corners === 'sharp' || corners === 'auto' && incoming >= 2*scale && outgoing >= 2*scale &&
        cosine <= Math.cos(50*Math.PI/180) && cosine >= -.5;
      return offsetPoint.call(this, j, k, sharp ?
        ClipperLib.JoinType.jtMiter : ClipperLib.JoinType.jtRound);
    };
    offset.AddPaths(cached.paths, ClipperLib.JoinType.jtRound, ClipperLib.EndType.etClosedPolygon);
    return radii.map(distance => {
      if (!cached.offsets.has(distance)) {
        const result = [];
        offset.Execute(result, distance*scale);
        let simple = combine(result, null, ClipperLib.ClipType.ctUnion)
          .filter(path => Math.abs(ClipperLib.Clipper.Area(path)) >= scale*scale && !isJoinPocket(path, distance));
        if (waveSeam && distance > 0) simple = joinWaveSeam(simple, waveSeam, distance);
        // Expanded letters can meet and create entirely new concave anchors.
        // Round these after union too; source fillets cannot prevent them.
        if (corners === 'round' && radius > 0 && distance !== 0) {
          simple = combine(simple.map(path => roundCorners(path, radius,
            point => isFrameCorner(point, distance) || isWaveTip(point, distance))),
            null, ClipperLib.ClipType.ctUnion);
        }
        // A stroke around a tiny enclosed space can read as a dot. Omit
        // those contours on expanded repetitions while preserving the source.
        if (distance > 0 && minimumPocketArea > 0) {
          const minimumArea = minimumPocketArea * scale * scale;
          simple = simple.filter(path => {
            const area = ClipperLib.Clipper.Area(path);
            return area >= 0 || -area >= minimumArea;
          });
        }
        cached.offsets.set(distance, simple.map(path => 'M ' + path.map(p =>
          `${p.X/scale} ${p.Y/scale}`).join(' L ') + ' Z').join(' '));
      }
      return cached.offsets.get(distance);
    });
  };
})();
