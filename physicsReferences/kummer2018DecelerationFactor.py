#!/usr/bin/env python3
# Independent reference values for the Kummer et al. (2018; MNRAS, 474, 388) self-interacting dark matter (SIDM)
# deceleration factor, chi_d, as tabulated in Galacticus by satelliteDecelerationSIDMKummer2018
# (source/satellites/deceleration_SIDM/Kummer2018.F90), for use by the unit test
# source/tests/SIDM_Kummer_deceleration.F90.
#
# Nothing here is taken from the Galacticus implementation. For a cross section dsigma/dtheta(theta, v), with total
# cross section sigma(v), equation (chid) of Kummer et al. (2018), including both the forward and backward scattering
# terms, is
#
#     chi_d = 1 - [1 / (sqrt(2) sigma)] int_0^theta_c cos(theta/2) sqrt(1 - x^2 + (1 + x^2) cos theta)
#                                         [dsigma/dtheta(theta) + dsigma/dtheta(pi - theta)] dtheta,
#
# with cos theta_c = (x^2 - 1) / (x^2 + 1). The cross section is the velocity-dependent (Rutherford-like) form of
# darkMatterParticleSIDMVelocityDependent,
#
#     dsigma/dtheta = sigma_0 w^4 sin(theta) / 2 / [w^2 + v^2 (1 - cos theta) / 2]^2,
#     sigma(v)      = sigma_0 w^2 / (w^2 + v^2),
#
# so that chi_d is independent of sigma_0. For v >> w the cross section is sharply forward-peaked (angular width
# ~2w/v), and at small x chi_d results from a near-cancellation between its two terms, so it is sensitive to errors in
# the integral.
#
# The integral is evaluated two independent ways, which must agree:
#   1. directly in theta, with breakpoints placed at multiples of the forward peak's width;
#   2. after substituting u = 1 - cos theta (which removes the sin theta of dsigma/dtheta, and maps pi - theta to
#      2 - u), giving a smooth integrand on [0, 2 / (1 + x^2)].
#
# Andrew Benson, Claude (2026)

import math
from scipy.integrate import quad

def chiDecelerationTheta(x, v, w):
    """chi_d from direct integration over theta."""
    thetaCritical = math.acos((x**2-1.0)/(x**2+1.0))
    def crossSectionDifferential(theta):
        # dsigma/dtheta / sigma_0.
        return w**4*0.5*math.sin(theta)/(w**2+0.5*v**2*(1.0-math.cos(theta)))**2
    def integrand(theta):
        return                                                                    \
            +math.cos(0.5*theta)                                                  \
            *math.sqrt(max(0.0, 1.0-x**2+(1.0+x**2)*math.cos(theta)))             \
            *(crossSectionDifferential(theta)+crossSectionDifferential(math.pi-theta))
    width       = 2.0*w/v
    breakpoints = sorted(set([0.0]+[p for p in (0.1*width, width, 10.0*width, 100.0*width) if p < thetaCritical]+[thetaCritical]))
    integral    = sum(quad(integrand, a, b, epsabs=0.0, epsrel=1.0e-13, limit=500)[0] for a, b in zip(breakpoints[:-1], breakpoints[1:]))
    return 1.0-integral/(w**2/(w**2+v**2))/math.sqrt(2.0)

def chiDecelerationU(x, v, w):
    """chi_d from integration over u = 1 - cos(theta)."""
    uCritical = 2.0/(1.0+x**2)
    def integrand(u):
        # cos(theta/2) = sqrt(1 - u/2); 1 - x^2 + (1 + x^2) cos(theta) = 2 - (1 + x^2) u; dtheta = du / sin(theta), which
        # cancels the sin(theta) (= sin(pi - theta)) of both cross section terms.
        return                                                     \
            +math.sqrt(1.0-0.5*u)                                  \
            *math.sqrt(max(0.0, 2.0-(1.0+x**2)*u))                 \
            *w**4*0.5                                              \
            *(                                                     \
              +1.0/(w**2+0.5*v**2*     u )**2                      \
              +1.0/(w**2+0.5*v**2*(2.0-u))**2                      \
             )
    width       = 2.0*(w/v)**2
    breakpoints = sorted(set([0.0]+[p for p in (0.1*width, width, 10.0*width, 100.0*width) if p < uCritical]+[uCritical]))
    integral    = sum(quad(integrand, a, b, epsabs=0.0, epsrel=1.0e-13, limit=500)[0] for a, b in zip(breakpoints[:-1], breakpoints[1:]))
    return 1.0-integral/(w**2/(w**2+v**2))/math.sqrt(2.0)

# Points used by the unit test: characteristic velocity w = 50 km/s, relative velocity v = 10^4 km/s (both are nodes of
# the tabulation's pinned lattices, so no interpolation enters the comparison).
w = 50.0
print(f"{'x':>5} {'v [km/s]':>10} {'chi_d (theta)':>22} {'chi_d (u)':>22} {'relative difference':>20}")
for x, v in ((0.1, 1.0e4), (0.7, 1.0e4)):
    chiTheta = chiDecelerationTheta(x, v, w)
    chiU     = chiDecelerationU    (x, v, w)
    print(f"{x:5.1f} {v:10.3e} {chiTheta:22.15e} {chiU:22.15e} {abs(chiTheta-chiU)/chiU:20.2e}")
    assert abs(chiTheta-chiU) < 1.0e-9*abs(chiU), "the two evaluations of chi_d disagree"
