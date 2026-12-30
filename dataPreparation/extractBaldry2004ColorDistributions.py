#!/usr/bin/env python3
"""Extract the u-r color distributions of Baldry et al. (2004) used by Galacticus from the paper's PostScript figures.

Galacticus' colorDistributionSDSS analysis compares model galaxies with the u-r color distributions of SDSS galaxies in
sixteen 0.5-magnitude bins of r-band absolute magnitude, from Baldry et al. (2004; ApJ; 600; 681; Figures 3 and 4). The
file it reads is static/observations/galaxyColors/colorDistributionsBaldry2004.hdf5 in the Galacticus datasets
repository. This script rebuilds the distributions in that file from the figures themselves.

The arXiv source of the paper (astro-ph/0309710) includes the figures as the PostScript written by IDL, f03.ps and
f04.ps, in which every plotted symbol and error bar is a vector path. Each figure has eight panels (two columns, four
rows, ordered left to right then top to bottom), and panel i of the two figures together shows the distribution for
-23.5+0.5i < M_r < -23.0+0.5i (labeled M_r=-23.25, ..., -15.75 in the figures). Each panel shows 28 points, the
V/V_max-weighted galaxy counts in color bins of width 0.1, as crosses (IDL symbol 7) with vertical error bars. The
script reads:

  * the color of each point from the position of its error bar, using the x-axis (u-r=0 at the left edge of each
    panel, 3.5 at the right edge);
  * the count from the center of its cross, using the y-axis (zero at the bottom edge of each panel; its scale is
    irrelevant, since each distribution is normalized below). The center is the midpoint of the error bar where the bar
    lies wholly within the panel, and otherwise is found from the diagonals of the cross, which are clipped at the panel
    edges along with the bar;
  * the error from the half-length of the error bar, or, where the bar is clipped at one edge of the panel, from the
    distance between the center and its other end. (Error bars which lie wholly within a panel are symmetric to within
    the 1/1000 cm resolution of the PostScript.)

Each distribution is then normalized to unit area (the sum of the counts times the bin width of 0.1 is one), as the
analysis expects, with the errors scaled by the same factor.

Earlier versions of the file were digitized by hand from the PDF figures. Distributions 01 and 15 of that version agree
with this extraction to 1e-4, but the others had errors in some bins collapsed to 1e-4-1e-3, the errors of distribution
13 set to a fixed fraction (0.193) of the values, small counts (0.01-0.04) recorded as zero, and missing end bins.

Usage:

    extractBaldry2004ColorDistributions.py [FILE] [--source TARBALL] [--check]

FILE defaults to $GALACTICUS_DATA_PATH/static/observations/galaxyColors/colorDistributionsBaldry2004.hdf5. TARBALL is
the arXiv source of the paper (https://arxiv.org/e-print/astro-ph/0309710); if it is not given, it is downloaded. Without
--check the distributions in FILE are rewritten in place (all other groups and attributes are kept; provenance
attributes are added). With --check nothing is written: the script reports any difference between the stored and
extracted distributions, and exits with status 1 if there is one.

Requires numpy and h5py.
"""

import argparse
import datetime
import io
import os
import re
import subprocess
import sys
import tarfile
import urllib.request

import h5py
import numpy as np

sourceURL = "https://arxiv.org/e-print/astro-ph/0309710"
figures = ("f03.ps", "f04.ps")
# Panel geometry in PostScript units (1/1000 cm), common to both figures.
panelLeft = (925.0, 9815.0)                       # Left edges of the two columns.
panelBottom = (15440.0, 10440.0, 5440.0, 440.0)   # Bottom edges of the four rows, top row first.
panelWidth = 7780.0
panelHeight = 4413.0
colorMaximum = 3.5                                # The u-r color at the right edge of each panel (zero at the left).
colorBinWidth = 0.1
countPoints = 28
# Drawing state of the crosses and error bars: solid black lines of width 40.
dataLineWidth = 40.0
dataColor = (0.0, 0.0, 0.0)


def readSource(tarball):
    """Return the PostScript of each figure, read from the arXiv source tarball (downloaded if not given)."""
    if tarball is None:
        request = urllib.request.Request(sourceURL, headers={"User-Agent": "galacticusDevTools"})
        with urllib.request.urlopen(request) as response:
            content = response.read()
    else:
        with open(tarball, "rb") as file:
            content = file.read()
    with tarfile.open(fileobj=io.BytesIO(content), mode="r:*") as archive:
        return {name: archive.extractfile(name).read().decode("latin-1") for name in figures}


def segments(postScript):
    """Return the straight line segments of the data (crosses and error bars) in IDL-generated PostScript.

    IDL draws with the procedures defined in its prolog: "x y M" (moveto), "dx dy R" (rlineto), "x y P" (lineto), "dx
    dy N" (rmoveto) and "D" (stroke, keeping the current point). Only segments drawn with the line width and color of
    the data are returned.
    """
    body = postScript[postScript.index("%%EndPageSetup"):]
    stack = []
    current = None
    lineWidth = None
    color = None
    found = []
    for token in re.findall(r"\(.*?\)|\S+", body):
        try:
            stack.append(float(token))
            continue
        except ValueError:
            pass
        if token == "M":
            y, x = stack.pop(), stack.pop()
            current = (x, y)
        elif token == "P" or token == "R":
            y, x = stack.pop(), stack.pop()
            point = (x, y) if token == "P" else (current[0] + x, current[1] + y)
            if lineWidth == dataLineWidth and color == dataColor and point != current:
                found.append((current, point))
            current = point
        elif token == "N":
            dy, dx = stack.pop(), stack.pop()
            current = (current[0] + dx, current[1] + dy)
        elif token == "setlinewidth":
            lineWidth = stack.pop()
        elif token == "setrgbcolor":
            blue, green, red = stack.pop(), stack.pop(), stack.pop()
            color = (red, green, blue)
        stack = []
    return found


def panelData(segmentsData, left, bottom):
    """Return the colors, counts (in PostScript units above the axis) and errors of the points in one panel."""
    top = bottom + panelHeight
    right = left + panelWidth
    inPanel = [s for s in segmentsData
               if left < s[0][0] < right and bottom - 1.0 <= s[0][1] <= top + 1.0]
    bars = [s for s in inPanel if s[0][0] == s[1][0]]
    diagonals = [s for s in inPanel if s[0][0] != s[1][0]]
    colors, counts, errors = [], [], []
    for (start, end) in sorted(bars):
        x = start[0]
        low, high = sorted((start[1], end[1]))
        clippedLow = low <= bottom + 0.5
        clippedHigh = high >= top - 0.5
        if clippedLow and clippedHigh:
            sys.exit(f"extractBaldry2004ColorDistributions.py: the error bar at x={x} is clipped at both ends")
        if not clippedLow and not clippedHigh:
            center = 0.5 * (low + high)
            error = 0.5 * (high - low)
        else:
            # Find the center from the diagonals of the cross which pass over this x.
            centers = []
            for (p, q) in diagonals:
                if min(p[0], q[0]) - 1.0 <= x <= max(p[0], q[0]) + 1.0:
                    slope = (q[1] - p[1]) / (q[0] - p[0])
                    centers.append(p[1] + slope * (x - p[0]))
            centers = [c for c in centers if low - 200.0 <= c <= high + 200.0]
            if not centers:
                sys.exit(f"extractBaldry2004ColorDistributions.py: no cross found for the error bar at x={x}")
            center = float(np.median(centers))
            error = high - center if clippedLow else center - low
        colors.append((x - left) / panelWidth * colorMaximum)
        counts.append(center - bottom)
        errors.append(error)
    colors = np.array(colors)
    # Colors are bin centers, on a grid of spacing 0.1 offset by half a bin.
    grid = np.round(colors / colorBinWidth - 0.5) + 0.5
    if len(colors) != countPoints or np.max(np.abs(colors / colorBinWidth - grid)) > 0.05 \
       or not np.allclose(np.diff(grid), 1.0):
        sys.exit(f"extractBaldry2004ColorDistributions.py: the panel at ({left}, {bottom}) does not hold "
                 f"{countPoints} points on consecutive color bins")
    return grid * colorBinWidth, np.array(counts), np.array(errors)


def extract(postScripts):
    """Return the 16 normalized distributions as a list of (color, distribution, error) arrays."""
    distributions = []
    for name in figures:
        segmentsData = segments(postScripts[name])
        for bottom in panelBottom:
            for left in panelLeft:
                color, count, error = panelData(segmentsData, left, bottom)
                if np.any(count < -1.0):
                    sys.exit("extractBaldry2004ColorDistributions.py: a point lies below the axis")
                count = np.maximum(count, 0.0)
                normalization = count.sum() * colorBinWidth
                distributions.append((color, count / normalization, error / normalization))
    return distributions


def gitRevision():
    """Return the git revision of this script, marked if it has uncommitted changes."""
    directory = os.path.dirname(os.path.abspath(__file__))
    try:
        revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=directory, capture_output=True, text=True,
                                  check=True).stdout.strip()
        status = subprocess.run(["git", "status", "--porcelain", "--", os.path.basename(__file__)], cwd=directory,
                                capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return revision + ("-modified" if status else "")


def copyAttributes(source, destination):
    for name, value in source.attrs.items():
        destination.attrs[name] = value


def rewrite(fileName, distributions):
    """Write a new copy of the file with the extracted distributions, then replace the original with it."""
    fileNameNew = fileName + ".new"
    with h5py.File(fileName, "r") as source, h5py.File(fileNameNew, "w") as destination:
        copyAttributes(source, destination)
        destination.attrs["provenance"] = np.bytes_(
            "Extracted from the vector PostScript of Figures 3 and 4 in the arXiv source of the paper "
            f"({sourceURL}).")
        destination.attrs["converter"] = np.bytes_(
            "galacticusDevTools/dataPreparation/extractBaldry2004ColorDistributions.py")
        destination.attrs["gitRevisionConverter"] = np.bytes_(gitRevision())
        destination.attrs["timestamp"] = np.bytes_(datetime.datetime.now().isoformat(timespec="seconds"))
        for name, item in source.items():
            match = re.fullmatch(r"distribution(\d\d)", name)
            if not match:
                source.copy(item, destination)
                continue
            color, distribution, error = distributions[int(match.group(1)) - 1]
            group = destination.create_group(name)
            copyAttributes(item, group)
            for dataName, values in (("color", color), ("distribution", distribution), ("distributionError", error)):
                dataset = group.create_dataset(dataName, data=values.astype(item[dataName].dtype))
                copyAttributes(item[dataName], dataset)
    os.replace(fileNameNew, fileName)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("file", nargs="?",
                        default=os.path.join(os.environ.get("GALACTICUS_DATA_PATH", "."), "static", "observations",
                                             "galaxyColors", "colorDistributionsBaldry2004.hdf5"))
    parser.add_argument("--source", help="the arXiv source tarball of the paper (downloaded if not given)")
    parser.add_argument("--check", action="store_true",
                        help="report differences from the extracted distributions, and exit with status 1 if there "
                             "are any")
    arguments = parser.parse_args()
    distributions = extract(readSource(arguments.source))
    differs = False
    with h5py.File(arguments.file, "r") as file:
        for i, (color, distribution, error) in enumerate(distributions):
            group = file[f"distribution{i + 1:02d}"]
            magnitudeMinimum = -23.5 + 0.5 * i
            if not np.isclose(group.attrs["magnitudeMinimum"], magnitudeMinimum) \
               or not np.isclose(group.attrs["magnitudeMaximum"], magnitudeMinimum + 0.5):
                sys.exit(f"extractBaldry2004ColorDistributions.py: distribution{i + 1:02d} does not span "
                         f"{magnitudeMinimum} < M_r < {magnitudeMinimum + 0.5}")
            colorStored = group["color"][:]
            distributionStored = group["distribution"][:]
            errorStored = group["distributionError"][:]
            same = len(colorStored) == len(color) \
                and np.allclose(colorStored, color, rtol=0.0, atol=1.0e-6) \
                and np.allclose(distributionStored, distribution, rtol=0.0, atol=1.0e-9) \
                and np.allclose(errorStored, error, rtol=0.0, atol=1.0e-9)
            differs = differs or not same
            print(f"distribution{i + 1:02d} ({magnitudeMinimum:+.1f} < M_r < {magnitudeMinimum + 0.5:+.1f}): "
                  f"{len(colorStored)} -> {len(color)} bins, u-r {color[0]:.2f}..{color[-1]:.2f}"
                  + ("" if same else "  (differs)"))
    if arguments.check:
        if differs:
            print("The stored distributions differ from those extracted from the figures.")
        sys.exit(1 if differs else 0)
    rewrite(arguments.file, distributions)
    print(f"Rewrote {arguments.file}")


if __name__ == "__main__":
    main()
