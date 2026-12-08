#!/usr/bin/env python3
# Build the SDSS-DR7 z<0.1 Hα luminosity function dataset, hAlphaLuminosityFunctionGunawardhana13SDSS.hdf5, read by Galacticus'
# luminosityFunctionGunawardhana2013SDSS output analysis, from Figure 11a of Gunawardhana et al. (2013; MNRAS; 433; 2764;
# arXiv:1305.5308).
#
# The paper gives no table of the luminosity function, but its figures are vector graphics (MATLAB output converted to PDF), so the
# plotted points can be read exactly from the figure's PDF content stream, with no image processing. In Figure 11a the SDSS z<0.1
# luminosity function is drawn as red triangles with error bars, in log10(Φ/Mpc⁻³ dex⁻¹) against log10(L_Hα/W). Filled triangles
# are the points the authors used in their fit; open triangles (the two faintest points) are those they regard as incomplete (the
# turn-over below 10^31.5 W is due to the Hα flux limit; their section 4), and are excluded here.
#
# Method:
#  * The content stream is decompressed and its path operators interpreted, recording each stroked or filled path with its color.
#  * Axes are calibrated from the major tick marks on the bottom and left axes, matched in order to their tick labels.
#  * Each data value is the centroid of its triangle marker (MATLAB centers the marker's centroid, not its bounding box, on the
#    data point). This is checked against the error bars: the errors are symmetric in Φ, so the mean of the two error bar caps,
#    taken in linear Φ, must coincide with the centroid.
#  * The error is half the separation of the caps, in linear Φ.
#  * Φ and its error are converted from per dex to per ln(L) (that is, divided by ln 10), as Galacticus' luminosity function
#    analyses expect, and luminosities from W to erg/s.
#
# Usage:
#   digitizeGunawardhana2013HalphaLuminosityFunctionSDSS.py [--figure Figure11a.pdf] [--output hAlphaLuminosityFunctionGunawardhana13SDSS.hdf5]
# If no figure is given, the arXiv source of the paper is downloaded and Figures_all/Figure11a.pdf is taken from it.
#
# Requires numpy, h5py, and gitpython.
#
# Andrew Benson, Claude (08-December-2026)

import argparse
import datetime
import hashlib
import io
import os
import re
import tarfile
import urllib.request
import zlib
import h5py
import numpy as np
from git import Repo

parser = argparse.ArgumentParser(description='Read the SDSS z<0.1 Hα luminosity function from Figure 11a of Gunawardhana et al. (2013).')
parser.add_argument('--figure', default=None                                      , help='path to Figures_all/Figure11a.pdf from the arXiv source of arXiv:1305.5308')
parser.add_argument('--output', default='hAlphaLuminosityFunctionGunawardhana13SDSS.hdf5', help='output HDF5 file')
args = parser.parse_args()

arXivID    = '1305.5308'
megaParsec = 3.08567758149137e22 # m.
figureName = 'Figures_all/Figure11a.pdf'

# Get the figure.
if args.figure is None:
    with urllib.request.urlopen(f'https://arxiv.org/e-print/{arXivID}') as response:
        archive = tarfile.open(fileobj=io.BytesIO(response.read()), mode='r:*')
    figureBytes = archive.extractfile(figureName).read()
else:
    with open(args.figure, 'rb') as file:
        figureBytes = file.read()
figureMD5 = hashlib.md5(figureBytes).hexdigest()

# Extract the page content stream.
objects  = dict(re.findall(rb'(\d+) 0 obj(.*?)endobj', figureBytes, re.S))
contents = re.search(rb'/Contents (\d+) 0 R', figureBytes).group(1)
stream   = objects[contents].split(b'stream', 1)[1].lstrip(b'\r\n')
stream   = zlib.decompress(stream[:stream.rfind(b'endstream')]).decode('latin-1')

# Collect the tick labels (text is drawn with a 10x scaling relative to the paths).
labels = [(10.0*float(x), 10.0*float(y), text) for x, y, text in re.findall(r'1 0 0 1 (\S+) (\S+) Tm\s*\(([-0-9]+)\)Tj', stream)]

# Interpret path operators.
operators = {'m', 'l', 'c', 'v', 'y', 're', 'h', 'S', 's', 'f', 'f*', 'B', 'B*', 'b', 'b*', 'n', 'RG', 'rg', 'G', 'g', 'w', 'q', 'Q',
             'cm', 'W', 'W*', 'gs', 'j', 'J', 'd', 'M', 'i', 'ri'}
paths    = []
current  = []
operands = []
color    = {'stroke': (0.0, 0.0, 0.0), 'fill': (0.0, 0.0, 0.0)}
for token in re.sub(r'BT.*?ET', ' ', stream, flags=re.S).split():
    if token not in operators:
        operands.append(token)
        continue
    a, operands = operands, []
    if   token == 'm':
        current.append([(float(a[0]), float(a[1]))])
    elif token == 'l':
        current[-1].append((float(a[0]), float(a[1])))
    elif token == 'c':
        current[-1].append((float(a[4]), float(a[5])))
    elif token in ('v', 'y'):
        current[-1].append((float(a[2]), float(a[3])))
    elif token == 're':
        x, y, w, h = map(float, a)
        current.append([(x, y), (x+w, y), (x+w, y+h), (x, y+h)])
    elif token in ('S', 's', 'f', 'f*', 'B', 'B*', 'b', 'b*', 'n'):
        if token != 'n':
            for points in current:
                paths.append({'stroked': token not in ('f', 'f*'), 'filled': token not in ('S', 's'),
                              'stroke': color['stroke'], 'fill': color['fill'], 'points': np.array(points)})
        current = []
    elif token == 'RG':
        color['stroke'] = tuple(float(v) for v in a[-3:])
    elif token == 'rg':
        color['fill'  ] = tuple(float(v) for v in a[-3:])
    elif token == 'G':
        color['stroke'] = (float(a[-1]),)*3
    elif token == 'g':
        color['fill'  ] = (float(a[-1]),)*3

# Calibrate the axes. Major ticks are the longer tick marks drawn from the bottom and left axes.
segments = [p['points'] for p in paths if p['stroked'] and len(p['points']) == 2]
vertical   = [s for s in segments if abs(s[0,0]-s[1,0]) < 1.0e-3 and abs(s[0,1]-s[1,1]) > 1.0]
horizontal = [s for s in segments if abs(s[0,1]-s[1,1]) < 1.0e-3 and abs(s[0,0]-s[1,0]) > 1.0]
axisBottom = min(s[:,1].min() for s in vertical  )
axisLeft   = min(s[:,0].min() for s in horizontal)
def majorTicks(candidates, axis, origin):
    # Tick marks start on the axis, and are short compared with the frame lines (which also start there).
    ticks   = [s for s in candidates if abs(s[:,1-axis].min()-origin) < 1.0e-3]
    span    = max(np.ptp(s[:,1-axis]) for s in ticks)
    ticks   = [s for s in ticks if np.ptp(s[:,1-axis]) < 0.1*span]
    lengths = np.array([np.ptp(s[:,1-axis]) for s in ticks])
    return np.unique(np.round([s[0,axis] for s, length in zip(ticks, lengths) if length > 0.75*lengths.max()], 2))
ticksX  = majorTicks(vertical  , 0, axisBottom)
ticksY  = majorTicks(horizontal, 1, axisLeft  )
labelsX = sorted(float(t) for x, y, t in labels if y < axisBottom and x > axisLeft)
labelsY = sorted(float(t) for x, y, t in labels if x < axisLeft  )
assert len(ticksX) == len(labelsX) == 9 and len(ticksY) == len(labelsY) == 8, f'unexpected axis ticks: {ticksX} {labelsX} {ticksY} {labelsY}'
calibrationX = np.polyfit(ticksX, labelsX, 1)
calibrationY = np.polyfit(ticksY, labelsY, 1)
assert np.abs(np.polyval(calibrationX, ticksX)-labelsX).max() < 1.0e-3 and np.abs(np.polyval(calibrationY, ticksY)-labelsY).max() < 1.0e-3, 'axes are not linear'

# Find the SDSS triangles (red outlines; the open, incomplete, points are drawn in a lighter shade), their fills, and the error bar
# caps.
red       = (1.0, 0.0, 0.0)
redLight  = (1.0, 0.800781, 0.599609)
triangles = [p['points'][:3] for p in paths if p['stroked'] and p['stroke'] in (red, redLight) and len(p['points']) == 4]
fills     = [p['points'][:3].mean(axis=0) for p in paths if p['filled'] and not p['stroked'] and p['fill'] == redLight and len(p['points']) == 4]
caps      = [s for s in horizontal if any(p['stroked'] and p['stroke'] in (red, redLight) and p['points'] is s for p in paths)]
points    = {}
for triangle in triangles:
    centroid = triangle.mean(axis=0)
    key      = round(centroid[0], 1)
    capsHere = [s[0,1] for s in caps if abs(s[:,0].mean()-centroid[0]) < 1.0]
    if len(capsHere) < 2:
        continue # The legend marker has no error bar.
    logL      = np.polyval(calibrationX, centroid[0])
    logPhi    = np.polyval(calibrationY, centroid[1])
    capLow    = np.polyval(calibrationY, min(capsHere))
    capHigh   = np.polyval(calibrationY, max(capsHere))
    filled    = any(np.hypot(*(fill-centroid)) < 1.0 for fill in fills)
    points[key] = (logL, logPhi, capLow, capHigh, filled)
points = [points[key] for key in sorted(points)]
assert len(points) == 14, 'expected 14 SDSS points'

# Check and convert.
logL     = []
phi      = []
phiError = []
for x, y, low, high, filled in points:
    midpoint = np.log10(0.5*(10.0**low+10.0**high))
    assert abs(midpoint-y) < 2.0e-3, f'error bar at log10(L/W)={x:.3f} is not centered on the marker'
    assert abs(x-round(x, 1)) < 5.0e-3, f'unexpected luminosity log10(L/W)={x:.3f}'
    print(f'log10(L/W)={x:6.3f}  log10(Φ/Mpc⁻³ dex⁻¹)={y:7.3f}  [{low:7.3f}, {high:7.3f}]  {"used" if filled else "excluded (incomplete)"}')
    if not filled:
        continue
    logL    .append(round(x, 1))
    phi     .append(10.0**y                     /np.log(10.0))
    phiError.append(0.5*(10.0**high-10.0**low)/np.log(10.0))
logL     = np.array(logL    )
phi      = np.array(phi     )
phiError = np.array(phiError)

# Write the dataset.
def ascii(text): return np.bytes_(text.encode('ascii'))
def utf8 (text): return np.bytes_(text.encode('utf-8'))
repo = Repo(os.path.dirname(os.path.abspath(__file__)), search_parent_directories=True)
with h5py.File(args.output, 'w') as file:
    file.attrs['label'         ] = ascii('Gunawardhana et al. (2013)')
    file.attrs['description'   ] = ascii('The SDSS-DR7 z<0.1 Halpha luminosity function of Gunawardhana et al. (2013).')
    file.attrs['reference'     ] = ascii('Gunawardhana et al. (2013; MNRAS; 433; 2764; Figure 11a)')
    file.attrs['referenceURL'  ] = ascii('https://ui.adsabs.harvard.edu/abs/2013MNRAS.433.2764G')
    file.attrs['note'          ] = ascii(
        'Luminosities are intrinsic: Gunawardhana et al. (2013, section 3.1) correct each galaxy for the fiber aperture, for'
        ' stellar absorption, and for dust obscuration within the galaxy. The obscuration correction uses the Balmer decrement,'
        ' BD=F(Halpha)/F(Hbeta), relative to its Case B value of 2.86, with the Cardelli et al. (1989) extinction curve, so that'
        ' L_int is proportional to (BD/2.86)^2.36. Galaxies with BD<2.86 (2% of the SDSS z<0.1 sample) are taken to have no'
        ' obscuration. Galaxies with no measured Hbeta flux (<0.1%), or with BD>10, are given a Balmer decrement estimated from the'
        ' relation between Balmer decrement and luminosity found for the SDSS sample (section 3.2). The SDSS line fluxes (from the'
        ' MPA-JHU DR7 catalog) are also corrected for Galactic extinction, and for stellar absorption by fitting the continuum.'
        ' Model luminosities compared with this luminosity function should therefore not be attenuated by dust. Only the points'
        ' used in the fit of Gunawardhana et al. (2013; filled symbols in their Figure 11a) are included: the two fainter points,'
        ' below 10^31.5 W, are affected by incompleteness due to the Halpha flux limit.'
    )
    file.attrs['provenance'    ] = ascii(
        'Read from the vector graphics of Figure 11a of Gunawardhana et al. (2013). This replaces an earlier table provided by Alex'
        ' Merson, which agreed with the published points above 10^33.8 W, but was up to 0.6 dex higher at fainter luminosities.'
    )
    file.attrs['script'        ] = ascii('galacticusDevTools/dataPreparation/digitizeGunawardhana2013HalphaLuminosityFunctionSDSS.py')
    file.attrs['scriptRevision'] = ascii(repo.head.object.hexsha)
    file.attrs['figureURL'     ] = ascii(f'https://arxiv.org/e-print/{arXivID} ({figureName})')
    file.attrs['figureMD5'     ] = ascii(figureMD5)
    file.attrs['timestamp'     ] = ascii(datetime.datetime.now().isoformat(timespec='seconds'))
    cosmology = file.create_group('cosmology')
    cosmology.attrs['HubbleConstant' ] = 70.0
    cosmology.attrs['OmegaMatter'    ] =  0.3
    cosmology.attrs['OmegaDarkEnergy'] =  0.7
    luminosity = file.create_dataset('luminosity', data=10.0**(logL+7.0))
    luminosity.attrs['units'    ] = utf8('ergs s⁻¹')
    luminosity.attrs['unitsInSI'] = 1.0e-7
    luminosity.attrs['note'     ] = utf8('line not contaminated by [N ɪɪ] doublet')
    for name, data, note in (
            ('luminosityFunction'     , phi     , 'The luminosity function is dn/dln(L_Halpha): the dn/dlog10(L_Halpha) values shown in Figure 11a'
                                                  ' of Gunawardhana et al. (2013) divided by ln(10).'                                              ),
            ('luminosityFunctionError', phiError, 'Errors are on dn/dln(L_Halpha), as for the luminosity function: half the separation of the'
                                                  ' error bar caps in Figure 11a, divided by ln(10).'                                              ),
    ):
        dataset = file.create_dataset(name, data=data)
        dataset.attrs['units'    ] = utf8('Mpc⁻³')
        dataset.attrs['unitsInSI'] = megaParsec**-3
        dataset.attrs['note'     ] = ascii(note)
