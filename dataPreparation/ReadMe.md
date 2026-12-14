# Data preparation

Scripts which build the datasets Galacticus reads from published catalogs and tables, recording
the provenance of every file they write.

### `extractSDSSBPTData.py`

Builds the HDF5 datasets of emission-line fluxes for star-forming galaxies and
AGN that Galacticus uses as observational constraints, drawn from the SDSS DR8
MPA-JHU value-added catalogs. The script downloads `galSpecExtra-dr8.fits` and
`galSpecLine-dr8.fits` if they are not already present, splits the sample by
BPT class, and writes
`emissionLineFluxesStarFormingSDSSDR8.hdf5` and
`emissionLineFluxesAGNSDSSDR8.hdf5` to
`${GALACTICUS_DATA_PATH}/static/observations/emissionLines/`. Each output
records its provenance (source URL, git revision of this script, MD5 checksums
of the input FITS files, and a timestamp) as HDF5 attributes.

Requires `numpy`, `h5py`, `astropy`, and `gitpython`, and the
`GALACTICUS_DATA_PATH` environment variable.

### `convertSKIRTOR.py`

Converts the SKIRTOR library of AGN dusty torus SEDs (Stalevski et al. 2012,
2016) into the HDF5 tabulation read by Galacticus' `dustAttenuationAGNTorusSKIRTOR`
and `dustEmissionSpectrumAGNTorusSKIRTOR` classes:

```
convertSKIRTOR.py skirtor_2016-7-18.zip SKIRTOR_2016-7-18.hdf5
```

The zip archive, and the `total_dust_mass_2016-7-18.txt` file to be placed alongside
it, are from the [SKIRTOR site](https://sites.google.com/site/skirtorus/sed-library).
For each of the 1920 models and 10 inclinations it writes the line-of-sight
transmission (direct/transparent), the scattered flux relative to the transparent
flux averaged over directions, and the dust emission per unit accretion-disk
luminosity, plus the dust emission averaged over directions. It checks that every
model shares one wavelength grid and that the transparent flux follows the
Netzer (1987) angular distribution SKIRTOR assumes. The output records its
provenance (source URL, MD5 checksum of the zip, git revision of this script,
and a timestamp) as HDF5 attributes. Galacticus looks for the result in
`dust/agnTorus/` under the dynamic datasets path.

Requires `numpy`, `h5py`, and `gitpython`.

### `convertCLUMPY.py`

Converts the CLUMPY library of AGN clumpy dusty torus SEDs (Nenkova et al. 2008a,b)
into the HDF5 tabulation read by Galacticus' `dustEmissionSpectrumAGNTorusCLUMPY`
class:

```
convertCLUMPY.py clumpy_models_201410_tvavg.hdf5 CLUMPY_201410_tvavg.hdf5
```

The input is the 1.2 GB file from the [CLUMPY site](https://www.clumpy.org/seds/).
For each of its 124,740 models (N0, Y, q, sigma, tauV) it averages the torus
spectrum (thermal emission plus scattered light, per unit AGN luminosity) over all
directions, integrating over the cosine of inclination with the spectrum
interpolated linearly in inclination, and writes it as one array indexed by the five
parameters and wavelength, together with each model's covering fraction and its
direction-averaged probability for the AGN to be seen unobscured. It checks that the
library is a complete grid. The output records its provenance (source URL, MD5
checksum of the input, git revision of this script, and a timestamp) as HDF5
attributes. Galacticus looks for the result in `dust/agnTorus/` under the dynamic
datasets path.

Requires `numpy`, `h5py`, and `gitpython`.

### `digitizeMoffett2016EarlyTypeFraction.py`

Builds `earlyTypeFractionGAMA.hdf5` (in `static/observations/morphology/` of the datasets
repository), read by Galacticus' `morphologicalFractionGAMAMoffett2016` output analysis. It
digitizes the spheroid-dominated (E plus S0-Sa) number fraction, and its 68.3% confidence band,
from Fig. 5 of Moffett et al. (2016; MNRAS; 457; 1308), and inverts the Cameron (2011) binomial
interval used for that band to find the effective number of galaxies in each stellar mass bin.
Each line and band edge is fitted segment by segment between the plotted masses, using only the
columns where it is clearly visible; the header comment of the script describes each step. The
fractions are cross-checked against the separately digitized E and S0-Sa lines, and the counts
against the two band edges and the E band, which agree to a few percent except in the lowest
mass bin, where the band is only three pixels wide. The output records its provenance (source,
figure URL and MD5 checksum, git revision of this script, and a timestamp) as HDF5 attributes.

```
digitizeMoffett2016EarlyTypeFraction.py [--figure f5.png] [--output earlyTypeFractionGAMA.hdf5]
```

Without `--figure`, the arXiv source of the paper (arXiv:1512.02342) is downloaded and `f5.png`
is taken from it. Requires `numpy`, `scipy`, `h5py`, `Pillow`, and `gitpython`.

### `digitizeGunawardhana2013HalphaLuminosityFunctionSDSS.py`

Builds `hAlphaLuminosityFunctionGunawardhana13SDSS.hdf5` (in `static/observations/luminosityFunctions/`
of the datasets repository), read by Galacticus' `luminosityFunctionGunawardhana2013SDSS` output
analysis. It reads the SDSS-DR7 z<0.1 Hα luminosity function from Fig. 11a of Gunawardhana et al.
(2013; MNRAS; 433; 2764). That figure is vector graphics, so the script interprets the path
operators of its PDF content stream directly: the axes are calibrated from the major tick marks,
each value is the centroid of its triangle marker (checked against the midpoint of its error bar),
and each error is half the separation of the error bar caps. Only the filled points, which the
authors used in their fit, are kept; the two open points below 10^31.5 W are incomplete. Values
are converted from per dex to per ln(L), and the output records its provenance (source, figure
URL and MD5 checksum, git revision of this script, and a timestamp) as HDF5 attributes.

```
digitizeGunawardhana2013HalphaLuminosityFunctionSDSS.py [--figure Figure11a.pdf] [--output hAlphaLuminosityFunctionGunawardhana13SDSS.hdf5]
```

Without `--figure`, the arXiv source of the paper (arXiv:1305.5308) is downloaded and
`Figures_all/Figure11a.pdf` is taken from it. Requires `numpy`, `h5py`, and `gitpython`.

### `binKormendyHo2013.py`

Computes the binned black hole-bulge mass relation in `blackHoleMassVsBulgeMass_KormendyHo2013.hdf5`
(in `static/observations/blackHoles/` of the datasets repository), read by Galacticus'
`blackHoleBulgeRelation` output analysis. The per-galaxy masses of Kormendy & Ho (2013; ARA&A; 51; 511)
are already in that file. In each of its bulge-mass bins (`massBulgeBinned`), the script computes the
unweighted mean of log10(M_BH), which is the quantity the analysis computes for model galaxies, and
its standard error, s/sqrt(N). It drops placeholder rows (all masses and errors zero), and records
its provenance (this script and its git revision, and a timestamp) as HDF5 attributes.

```
binKormendyHo2013.py [FILE] [--check]
```

`FILE` defaults to the file under `$GALACTICUS_DATA_PATH`, which is rewritten in place. With `--check`
nothing is written: the script reports any difference between the stored and recomputed values, and
exits with status 1 if there is one. Requires `numpy` and `h5py`.

### `extractBaldry2004ColorDistributions.py`

Extracts the u-r color distributions in `colorDistributionsBaldry2004.hdf5` (in
`static/observations/galaxyColors/` of the datasets repository), read by Galacticus' `colorDistributionSDSS` output
analysis. The arXiv source of Baldry et al. (2004; ApJ; 600; 681; astro-ph/0309710) includes Figures 3 and 4 as the
PostScript written by IDL, in which every plotted point and error bar is a vector path. For each of the sixteen panels
(0.5-magnitude bins of M_r), the script reads the 28 V/V_max-weighted counts and their errors from those paths (allowing
for error bars clipped at the panel edges), normalizes each distribution to unit area, and records its provenance (the
source, this script and its git revision, and a timestamp) as HDF5 attributes. It replaces an earlier hand digitization,
which had collapsed errors, zeroed small counts and missing end bins in several distributions.

```
extractBaldry2004ColorDistributions.py [FILE] [--source TARBALL] [--check]
```

`FILE` defaults to the file under `$GALACTICUS_DATA_PATH`, which is rewritten in place. `TARBALL` is the arXiv source
of the paper; it is downloaded if not given. With `--check` nothing is written: the script reports any difference
between the stored and extracted distributions, and exits with status 1 if there is one. Requires `numpy` and `h5py`.

### `stellarYields/`

Converters that turn published stellar nucleosynthesis yield tables into the XML
formats Galacticus reads, writing them into the datasets repository. These let
alternative yield sets be added -- and regenerated -- reproducibly: every file
written records its science source, the transcription source where the numbers
came from a redistribution rather than the paper, the retrieval date, the exact
input files, and the script that produced it. The yield files previously shipped
in the datasets repository were built by hand with no such record.

A shared module, `stellarYields/galacticusYieldTables.py`, supplies the writers
for both formats (per-star stellar properties, and Type Ia supernova yields), the
element/atomic-number lookup taken from Galacticus' own atomic data file, and the
provenance record. See `stellarYields/ReadMe.md` for the format conventions --
notably that stellar-properties yields are *net* (and may be negative) while the
Type Ia reader sums every isotope present, so those files must contain metals
only.

```
./stellarYields/convertIwamoto1999.py [--models W7 WDD2 ...]
```
