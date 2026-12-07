#!/usr/bin/env python3
# Build the GAMA early-type (spheroid-dominated) number fraction dataset, earlyTypeFractionGAMA.hdf5, read by Galacticus'
# morphologicalFractionGAMAMoffett2016 output analysis, by digitizing Fig. 5 of Moffett et al. (2016; MNRAS; 457; 1308;
# arXiv:1512.02342).
#
# That figure shows, as a function of stellar mass, the fraction by number (with V/Vmax weights) of galaxies of each morphological
# class, as lines with bands giving 68.3% binomial confidence intervals computed with the Cameron (2011) beta distribution method.
# The "Spheroid Dominated" class is E plus S0-Sa. This script digitizes the spheroid-dominated fraction at each plotted stellar mass,
# and its confidence band, and inverts the Cameron (2011) interval to find the effective number of galaxies, n, in each bin (the
# fractions are V/Vmax-weighted, so n is an effective count, not a raw count). The fraction, f, is written as countEarly=f*n, with
# countAll=n.
#
# Method:
#  * Axes are calibrated from the major tick marks of the figure frame.
#  * Each plotted line is piecewise linear between the plotted stellar masses, as is each edge of its band. So each line and band
#    edge is fitted (robustly) with a straight line on each segment between consecutive stellar masses, using only the columns where
#    it is clearly visible, and evaluated at the segment ends. The two segments meeting at a point give independent estimates there,
#    which are averaged.
#  * The spheroid-dominated line is dashed, and at low mass lies partly beneath the E line. Where fewer than 60% of the columns of a
#    segment show the full line width, the line center is found from its upper edge and the line width. Where the fit to a segment
#    is poor (rms > 1 pixel; only the first segment) the fraction there is taken instead as the sum of the separately digitized E
#    and S0-Sa fractions (which reproduce the spheroid-dominated fraction to 0.0005 at every other point).
#  * Effective counts are found by inverting the Cameron (2011) interval for each clean band edge: the upper and lower edges of the
#    spheroid-dominated band, and the lower edge of the E band, which shares the same total count. Near f=0 or f=1 an edge can be
#    reached at two values of n; the one closest to the estimates from the other edges is used. At the highest mass the
#    spheroid-dominated band has zero width at the plotted point, while the E band (all galaxies there are E) reaches y=0.77, which
#    gives n=6.
#
# Usage:
#   digitizeMoffett2016EarlyTypeFraction.py [--figure f5.png] [--output earlyTypeFractionGAMA.hdf5]
# If no figure is given, the arXiv source of the paper is downloaded and f5.png is taken from it.
#
# Requires numpy, scipy, h5py, Pillow, and gitpython.
#
# Andrew Benson, Claude (07-December-2026)

import argparse
import datetime
import hashlib
import io
import os
import tarfile
import urllib.request
import h5py
import numpy as np
from PIL import Image
from scipy.stats import beta
from git import Repo

parser = argparse.ArgumentParser(description='Digitize the GAMA spheroid-dominated fraction of Moffett et al. (2016a; Fig. 5).')
parser.add_argument('--figure', default=None                       , help='path to f5.png from the arXiv source of arXiv:1512.02342')
parser.add_argument('--output', default='earlyTypeFractionGAMA.hdf5', help='output HDF5 file')
args = parser.parse_args()

arXivID         = '1512.02342'
confidenceLevel = 0.683
massesLog       = np.round(np.arange(8.3, 11.51, 0.2), 1)

# Get the figure.
if args.figure is None:
    with urllib.request.urlopen(f'https://arxiv.org/e-print/{arXivID}') as response:
        archive = tarfile.open(fileobj=io.BytesIO(response.read()), mode='r:*')
    figureBytes = archive.extractfile('f5.png').read()
else:
    with open(args.figure, 'rb') as file:
        figureBytes = file.read()
figureMD5 = hashlib.md5(figureBytes).hexdigest()
image     = np.array(Image.open(io.BytesIO(figureBytes)).convert('RGB')).astype(int)
height, width, _ = image.shape

# Calibrate the axes from the major tick marks.
dark      = image.sum(axis=2) < 150
frameRows = np.where(dark.sum(axis=1) > 0.6*width )[0]
frameCols = np.where(dark.sum(axis=0) > 0.6*height)[0]
rowsTop   = frameRows[frameRows < height//2]; rowsBottom = frameRows[frameRows > height//2]
colsLeft  = frameCols[frameCols < width //2]; colsRight  = frameCols[frameCols > width //2]
top, bottom, left, right = rowsTop.max(), rowsBottom.min(), colsLeft.max(), colsRight.min()
def ticks(lengthAt, positions):
    """Return the centers of the groups of positions whose tick marks are long (major ticks)."""
    major = [p for p in positions if lengthAt(p) >= 25]
    groups = np.split(np.array(major), np.where(np.diff(major) > 2)[0]+1)
    return np.array([g.mean() for g in groups])
def lengthX(c):
    n = 0
    while dark[bottom-1-n, c]: n += 1
    return n
def lengthY(r):
    n = 0
    while dark[r, left+1+n]: n += 1
    return n
ticksX = ticks(lengthX, range(left+5, right-4))
ticksY = ticks(lengthY, range(top +5, bottom-4))
assert len(ticksX) == 7 and len(ticksY) == 6, f'unexpected major ticks: {ticksX} {ticksY}'
calibrationX = np.polyfit(np.arange(8.5, 11.51, 0.5)        , ticksX, 1)
calibrationY = np.polyfit(np.array([1.0,0.8,0.6,0.4,0.2,0.0]), ticksY, 1)
def column(x): return np.polyval(calibrationX, x)
def row   (y): return np.polyval(calibrationY, y)
def value (r): return (r-calibrationY[1])/calibrationY[0]
columns = column(massesLog)

# Pixel classifications.
def isLegend    (r, c): return 9.37 <= (c-calibrationX[1])/calibrationX[0] <= 9.58 and value(r) >= 0.76
lines = {
    'spheroid': lambda p:  80 <= p[0] <= 180 and p[1] <= 40 and p[2] <=  40,
    'E'       : lambda p: p[0] >= 235        and p[1] <= 40 and p[2] <=  40,
    'S0Sa'    : lambda p: 110 <= p[0] <= 165 and p[1] <= 40 and p[2] >= 215,
}
bands = {
    'spheroid': lambda p: (p[0] <= 228 and p[0]-p[1] >= 25 and abs(p[1]-p[2]) <= 20) or lines['spheroid'](p),
    'E'       : lambda p: (p[0] >= 235 and 120 <= p[1] <= 205 and 125 <= p[2] <= 210) or lines['E'](p),
}
def isWhitish(p): return p.min() >= 205 and p.max()-p.min() <= 40

def fitRobust(points):
    """Fit a straight line, iteratively rejecting points more than 3 sigma (robustly estimated) from it."""
    keep = np.ones(len(points), bool)
    for _ in range(6):
        fit       = np.polyfit(points[keep,0], points[keep,1], 1)
        residuals = points[:,1]-np.polyval(fit, points[:,0])
        sigma     = max(1.4826*np.median(np.abs(residuals[keep])), 0.3)
        keep      = np.abs(residuals) < 3.0*sigma
    return fit, residuals[keep].std()

def digitizeLine(name):
    """Digitize a line at each plotted stellar mass. Returns the value, and whether every segment fit was good."""
    isLine   = lines[name]
    segments = []
    for i in range(len(massesLog)-1):
        runs = []
        for c in range(int(columns[i])+6, int(columns[i+1])-5):
            rows = [r for r in range(top+1, bottom) if isLine(image[r,c]) and not isLegend(r, c)]
            if rows:
                for group in np.split(np.array(rows), np.where(np.diff(rows) > 3)[0]+1):
                    runs.append((c, group.min(), group.max(), len(group)))
        segments.append(np.array(runs, float))
    # Line width, perpendicular to the line.
    widths = []
    for runs in segments:
        if len(runs) >= 15:
            fit, _ = fitRobust(runs[:,:2])
            widths += list(runs[:,3]*np.cos(np.arctan(fit[0])))
    lineWidth = np.percentile(widths, 75)
    estimates = [[] for _ in massesLog]
    good      = [True for _ in massesLog]
    for i, runs in enumerate(segments):
        if len(runs) < 8: continue
        fitTop, _ = fitRobust(runs[:,:2])
        extent    = lineWidth/np.cos(np.arctan(fitTop[0]))
        full      = np.abs(runs[:,3]-extent) <= 2
        if full.sum() >= 0.6*len(runs):
            fit, rms = fitRobust(np.c_[runs[full,0], 0.5*(runs[full,1]+runs[full,2])])
        else:
            fit, rms = fitRobust(runs[:,:2])
            fit      = fit.copy()
            fit[1]  += 0.5*(extent-1.0)
        for j in (i, i+1):
            estimates[j].append(np.polyval(fit, columns[j]))
            good     [j] = good[j] and rms <= 1.0
    return np.array([value(np.mean(e)) if e else np.nan for e in estimates]), np.array(good)

def digitizeEdge(name, fraction, direction):
    """Digitize a band edge (direction -1 for the upper edge, +1 for the lower edge) at each plotted stellar mass, from the columns
    where the edge borders blank background."""
    isBand    = bands[name]
    estimates = [[] for _ in massesLog]
    for i in range(len(massesLog)-1):
        points = []
        for c in range(int(columns[i])+4, int(columns[i+1])-3):
            t = (c-columns[i])/(columns[i+1]-columns[i])
            r = int(round(row(fraction[i]+t*(fraction[i+1]-fraction[i]))))
            if not isBand(image[r,c]): continue
            while isBand(image[r+direction,c]): r += direction
            if isWhitish(image[r+direction,c]): points.append((c, r+0.5*direction))
        if len(points) < 8: continue
        fit, rms = fitRobust(np.array(points))
        if rms > 1.0: continue
        for j in (i, i+1): estimates[j].append(np.polyval(fit, columns[j]))
    return np.array([value(np.mean(e)) if e else np.nan for e in estimates])

def countRoots(fraction, edge, quantile):
    """Return all effective counts, n, for which the Cameron (2011) interval edge at the given quantile equals the given edge."""
    n = np.exp(np.linspace(np.log(2.0), np.log(2.0e5), 4000))
    g = beta.ppf(quantile, fraction*n+1.0, (1.0-fraction)*n+1.0)-edge
    roots = []
    for j in np.where(np.diff(np.sign(g)) != 0)[0]:
        roots.append(np.exp(np.log(n[j])+(np.log(n[j+1])-np.log(n[j]))*g[j]/(g[j]-g[j+1])))
    return roots

# Digitize the lines.
fractionSpheroid, goodSpheroid = digitizeLine('spheroid')
fractionE       , _            = digitizeLine('E'       )
fractionS0Sa    , _            = digitizeLine('S0Sa'    )
fractionS0Sa[-1] = 0.0  # The S0-Sa line ends at zero at the highest mass, where its band hides it.
fraction = np.where(goodSpheroid, fractionSpheroid, fractionE+fractionS0Sa)
fraction = np.where(fraction > 1.0-1.0e-3, 1.0, np.where(fraction < 1.0e-3, 0.0, fraction))

# Digitize the band edges.
quantileLower = 0.5*(1.0-confidenceLevel)
quantileUpper = 0.5*(1.0+confidenceLevel)
edges = [
    (digitizeEdge('spheroid', fraction , +1), fraction , quantileLower),
    (digitizeEdge('spheroid', fraction , -1), fraction , quantileUpper),
    (digitizeEdge('E'       , fractionE, +1), fractionE, quantileLower),
]
# At the highest mass, all galaxies are E, and the lower edge of the E band (which ends there) is read just inside the end point.
c = int(round(columns[-1]))-3
r = int(round(row(1.0)))
while not bands['E'](image[r,c]) or lines['E'](image[r,c]): r += 1
while bands['E'](image[r+1,c]): r += 1
edgeLowerEFinal = value(r+0.5)

# Find effective counts.
counts = np.empty(len(massesLog))
for i in range(len(massesLog)):
    candidates = []
    for edge, fractionEdge, quantile in edges:
        if np.isfinite(edge[i]) and 0.0 < min(fractionEdge[i], 1.0) < 1.0:
            roots = countRoots(min(fractionEdge[i], 1.0), edge[i], quantile)
            if roots: candidates.append(roots)
    if i == len(massesLog)-1:
        candidates = [[np.log(quantileLower)/np.log(edgeLowerEFinal)-1.0]]
    unique = [roots[0] for roots in candidates if len(roots) == 1]
    reference = np.exp(np.mean(np.log(unique))) if unique else max(max(roots) for roots in candidates)
    counts[i] = np.mean([min(roots, key=lambda n: abs(np.log(n/reference))) for roots in candidates])

for x, f, n in zip(massesLog, fraction, counts):
    print(f'log10(M*/M☉)={x:4.1f}  f={f:.4f}  n={n:7.1f}  k={f*n:8.3f}')

# Write the dataset.
def ascii(text): return np.bytes_(text.encode('ascii'))
repo = Repo(os.path.dirname(os.path.abspath(__file__)), search_parent_directories=True)
with h5py.File(args.output, 'w') as file:
    file.attrs['label' ] = ascii('Moffett et al. (2016)')
    file.attrs['source'] = ascii('Moffett et al. (2016; MNRAS; 457; 1308; Figure 5)')
    file.attrs['url'   ] = ascii('https://ui.adsabs.harvard.edu/abs/2016MNRAS.457.1308M')
    file.attrs['note'  ] = ascii(
        'Fraction by number (with V/Vmax weights) of spheroid-dominated (E and S0-Sa) galaxies as a function of stellar mass,'
        ' digitized from Figure 5 of Moffett et al. (2016). countAll is the effective number of galaxies in each bin, found by'
        ' inverting the Cameron (2011) beta distribution 68.3% binomial confidence intervals shown in that figure, and'
        ' countEarly=fraction*countAll.'
    )
    file.attrs['script'        ] = ascii('galacticusDevTools/dataPreparation/digitizeMoffett2016EarlyTypeFraction.py')
    file.attrs['scriptRevision'] = ascii(repo.head.object.hexsha)
    file.attrs['figureURL'     ] = ascii(f'https://arxiv.org/e-print/{arXivID} (f5.png)')
    file.attrs['figureMD5'     ] = ascii(figureMD5)
    file.attrs['timestamp'     ] = ascii(datetime.datetime.now().isoformat(timespec='seconds'))
    parameters = file.create_group('Parameters')
    parameters.attrs['HubbleConstant' ] = 70.0
    parameters.attrs['OmegaMatter'    ] =  0.3
    parameters.attrs['OmegaDarkEnergy'] =  0.7
    mass = file.create_dataset('mass', data=10.0**massesLog)
    mass.attrs['units'           ] = np.bytes_('M☉'.encode('utf-8'))
    mass.attrs['unitsInSI'       ] = 1.9891e30
    mass.attrs['scaling'         ] = ascii('linear')
    mass.attrs['cosmologyScaling'] = ascii('luminosity')
    for name, data, note in (
            ('countAll'  , counts         , 'Effective number of galaxies.'                                    ),
            ('countEarly', fraction*counts, 'Effective number of spheroid-dominated (E and S0-Sa) galaxies.'),
    ):
        dataset = file.create_dataset(name, data=data)
        dataset.attrs['unitsInSI'       ] = 1.0
        dataset.attrs['scaling'         ] = ascii('linear')
        dataset.attrs['cosmologyScaling'] = ascii('none')
        dataset.attrs['note'            ] = ascii(note)
