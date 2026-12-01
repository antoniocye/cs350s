"""Theorem 3 (tightened): numeric table, and an exact check on small instances.

Bound:  with k = rho/B, a = mu/rho, phi(a) = a - 1 - ln a, theta = k(1-a) - 1,
        if k*phi(a) >= 2 and theta > 0 then
        Pr[rho* > rho] <= e^-2 (2/C)^(2 theta) + C e^-3 (3/C)^(3 theta) + C e^-C.
"""
import math, random, sys, json

def phi(a): return a - 1 - math.log(a)
def bound(C, k, a):
    th = k * (1 - a) - 1
    if th <= 0 or k * phi(a) < 2: return 1.0
    return min(1.0, math.exp(-2) * (2 / C) ** (2 * th) + C * math.exp(-3) * (3 / C) ** (3 * th) + C * math.exp(-C))

def best_a(C, m, target):
    """Largest a (smallest rho = mu/a) meeting the target, for mean load mu = m*B."""
    lo, hi = 1e-6, 1 - 1e-9
    for _ in range(200):
        mid = (lo + hi) / 2
        if bound(C, m / mid, mid) <= target: lo = mid
        else: hi = mid
    return lo

def table():
    rows = []
    for C in (1 << 10, 1 << 16):
        for m in (0.25, 0.5, 1, 2, 4, 8, 16, 32, 64, 128, 256, 1024):
            a = best_a(C, m, 2.0 ** -40)
            rows.append(dict(C=C, mu_over_B=m, a=round(a, 4), k=round(m / a, 2), rho_over_mu=round(1 / a, 3),
                             beta_over_mu_eps0=round(2 / a, 3), theta=round(m / a * (1 - a) - 1, 2)))
    return rows

def exact_density(ws, pairs, C):
    """max_S W(S)/|S| by a subset (zeta) transform over all 2^C bin sets."""
    f = [0] * (1 << C)
    for w, (x, y) in zip(ws, pairs): f[(1 << x) | (1 << y)] += w
    for i in range(C):
        bit = 1 << i
        for S in range(1 << C):
            if S & bit: f[S] += f[S ^ bit]
    return max(f[S] / bin(S).count("1") for S in range(1, 1 << C))

def check(trials):
    rng = random.Random(11); out = []
    C, B = 10, 4
    for name, ws, k in (("all-B", [B] * 10, 4.0), ("all-B", [B] * 10, 5.0), ("mixed B/1", [B] * 5 + [1] * 20, 4.0),
                        ("all-1", [1] * 40, 4.0), ("B and B/2+1", [4, 3] * 5 + [4], 4.5), ("all-B", [B] * 20, 7.0)):
        N = sum(ws); mu = N / C; rho = k * B; a = mu / rho
        bad = 0
        for _ in range(trials):
            pairs = []
            for _w in ws:
                x = rng.randrange(C); pairs.append((x, (x + 1 + rng.randrange(C - 1)) % C))
            bad += exact_density(ws, pairs, C) > rho
        out.append(dict(C=C, B=B, family=name, N=N, k=k, a=round(a, 3), k_phi=round(k * phi(a), 2),
                        theta=round(k * (1 - a) - 1, 2), bound=bound(C, k, a), observed=bad / trials, trials=trials))
    return out

if __name__ == "__main__":
    t = table(); c = check(int(sys.argv[1]) if len(sys.argv) > 1 else 3000)
    json.dump(dict(table=t, check=c), open("density-bound.json", "w"), indent=1)
    print("C        mu/B     a      k   rho/mu  beta/mu(eps->0)  theta")
    for r in t: print("%-8d %-7g %.4f %7.2f %7.3f %10.3f %10.2f" % (r["C"], r["mu_over_B"], r["a"], r["k"], r["rho_over_mu"], r["beta_over_mu_eps0"], r["theta"]))
    print("\nexact check (C=10, B=4): family N k a k*phi theta bound observed")
    for r in c: print("%-12s N=%-3d k=%-4g a=%.3f kphi=%.2f theta=%.2f bound=%.3e observed=%.4f (%d trials)" % (r["family"], r["N"], r["k"], r["a"], r["k_phi"], r["theta"], r["bound"], r["observed"], r["trials"]))
