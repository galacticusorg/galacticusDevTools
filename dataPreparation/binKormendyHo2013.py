#!/usr/bin/env python3
"""Compute the binned black hole-bulge mass relation of Kormendy & Ho (2013) used by Galacticus.

Galacticus' blackHoleBulgeRelation analysis compares the mean of log10(M_BH) of model galaxies, in bins of bulge mass,
with the same quantity measured from the sample of Kormendy & Ho (2013; ARA&A; 51; 511; Tables 2 and 3). The file it
reads, static/observations/blackHoles/blackHoleMassVsBulgeMass_KormendyHo2013.hdf5 in the Galacticus datasets
repository, holds both the per-galaxy masses and the binned target. This script recomputes the binned target from the
per-galaxy masses in that file:

  * massBlackHoleMean is the unweighted mean of log10(M_BH) over the galaxies in each bin. This is the quantity the
    model computes (each model galaxy has equal weight). A mean weighted by the measurement errors alone (as in earlier
    versions of the file) lets the few black holes with errors of 0.005-0.01 dex dominate their bins, although the
    intrinsic scatter (about 0.3 dex) is far larger.
  * massBlackHoleMeanError is the standard error of that mean, s/sqrt(N), where s is the sample standard deviation
    (with Bessel's correction) of log10(M_BH) in the bin.

Bins are those already in the file (massBulgeBinned gives their centers, which must be uniformly spaced): a galaxy is
in a bin if its log10(M_bulge) lies in [center-width/2, center+width/2). Galaxies outside every bin are not used.

Earlier versions of the file also ended with a placeholder row (every mass and error zero), left when objects excluded
by Kormendy & Ho were removed. Such rows are dropped.

Usage:

    binKormendyHo2013.py [FILE] [--check]

FILE defaults to $GALACTICUS_DATA_PATH/static/observations/blackHoles/blackHoleMassVsBulgeMass_KormendyHo2013.hdf5.
Without --check the file is rewritten in place (all other datasets and attributes are kept; provenance attributes are
added). With --check nothing is written: the script reports any difference between the stored and recomputed binned
target, or any placeholder row, and exits with status 1 if there is one.

Requires numpy and h5py.
"""

import argparse
import datetime
import os
import subprocess
import sys

import h5py
import numpy as np

perGalaxy = ("massBlackHole", "massBlackHoleError", "massBulge", "massBulgeError")
description = {
    "massBlackHoleMean":
        "Unweighted mean of log10(black hole mass) over the galaxies in each bin of bulge mass.",
    "massBlackHoleMeanError":
        "Standard error of the mean, s/sqrt(N), where s is the sample standard deviation of log10(black hole mass) in "
        "the bin.",
}


def readSample(file):
    """Read the per-galaxy arrays, dropping placeholder rows (all values zero)."""
    columns = {name: file[name][:] for name in perGalaxy}
    placeholder = np.all([columns[name] == 0.0 for name in perGalaxy], axis=0)
    columns = {name: values[~placeholder] for name, values in columns.items()}
    if np.any(columns["massBlackHole"] <= 0.0) or np.any(columns["massBlackHoleError"] <= 0.0):
        sys.exit("binKormendyHo2013.py: a galaxy has a non-positive log black hole mass or error")
    return columns, int(placeholder.sum())


def binnedTarget(columns, centers):
    """Return the unweighted mean of log10(M_BH) in each bin, its standard error, and the number of galaxies."""
    spacing = np.diff(centers)
    if not np.allclose(spacing, spacing[0], rtol=0.0, atol=1.0e-9):
        sys.exit("binKormendyHo2013.py: bin centers are not uniformly spaced")
    width = spacing[0]
    mean = np.empty(len(centers))
    error = np.empty(len(centers))
    count = np.empty(len(centers), dtype=int)
    for i, center in enumerate(centers):
        inBin = (columns["massBulge"] >= center - 0.5 * width) & (columns["massBulge"] < center + 0.5 * width)
        count[i] = inBin.sum()
        if count[i] < 2:
            sys.exit(f"binKormendyHo2013.py: the bin centered at {center:.3f} holds fewer than two galaxies")
        massBlackHole = columns["massBlackHole"][inBin]
        mean[i] = massBlackHole.mean()
        error[i] = massBlackHole.std(ddof=1) / np.sqrt(count[i])
    return mean, error, count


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


def rewrite(fileName, columns, mean, error):
    """Write a new copy of the file with the recomputed arrays, then replace the original with it."""
    fileNameNew = fileName + ".new"
    with h5py.File(fileName, "r") as source, h5py.File(fileNameNew, "w") as destination:
        copyAttributes(source, destination)
        destination.attrs["converter"] = np.bytes_("galacticusDevTools/dataPreparation/binKormendyHo2013.py")
        destination.attrs["gitRevisionConverter"] = np.bytes_(gitRevision())
        destination.attrs["timestamp"] = np.bytes_(datetime.datetime.now().isoformat(timespec="seconds"))
        replacement = dict(columns, massBlackHoleMean=mean, massBlackHoleMeanError=error)
        for name, item in source.items():
            if isinstance(item, h5py.Group):
                group = destination.create_group(name)
                copyAttributes(item, group)
                for child in item:
                    source.copy(item[child], group)
                continue
            dataset = destination.create_dataset(name, data=replacement.get(name, item[()]))
            copyAttributes(item, dataset)
            if name in description:
                dataset.attrs["description"] = np.bytes_(description[name])
    os.replace(fileNameNew, fileName)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("file", nargs="?",
                        default=os.path.join(os.environ.get("GALACTICUS_DATA_PATH", "."), "static", "observations",
                                             "blackHoles", "blackHoleMassVsBulgeMass_KormendyHo2013.hdf5"))
    parser.add_argument("--check", action="store_true",
                        help="report differences from the recomputed target, and exit with status 1 if there are any")
    arguments = parser.parse_args()
    with h5py.File(arguments.file, "r") as file:
        columns, placeholders = readSample(file)
        centers = file["massBulgeBinned"][:]
        meanStored = file["massBlackHoleMean"][:]
        errorStored = file["massBlackHoleMeanError"][:]
    mean, error, count = binnedTarget(columns, centers)
    print(f"{len(columns['massBlackHole'])} galaxies, {count.sum()} of them in the {len(centers)} bins; "
          f"{placeholders} placeholder row(s)")
    print(" log10(M_bulge)   N   mean (stored -> computed)   error (stored -> computed)")
    for i in range(len(centers)):
        print(f"   {centers[i]:7.3f}     {count[i]:3d}    {meanStored[i]:6.3f} -> {mean[i]:6.3f}"
              f"                {errorStored[i]:5.3f} -> {error[i]:5.3f}")
    if arguments.check:
        differs = not (np.allclose(meanStored, mean, rtol=0.0, atol=1.0e-9)
                       and np.allclose(errorStored, error, rtol=0.0, atol=1.0e-9))
        if differs:
            print("The stored binned target differs from the one recomputed from the per-galaxy masses.")
        if placeholders > 0:
            print("The per-galaxy arrays contain placeholder rows.")
        sys.exit(1 if differs or placeholders > 0 else 0)
    rewrite(arguments.file, columns, mean, error)
    print(f"Rewrote {arguments.file}")


if __name__ == "__main__":
    main()
