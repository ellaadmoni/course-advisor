"""רווח סמך וילסון לשיעור הצלחה (כמו במחברת של מפגש 5)."""
from math import sqrt


def wilson(k, n, z=1.96):
    """מחזיר (lo, hi) לרווח 95% של p, כש-k הצלחות מתוך n."""
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


if __name__ == "__main__":
    # בדיקה מול הדוגמה מהשיעור: 5 מתוך 6 נותן רווח רחב מאוד
    lo, hi = wilson(5, 6)
    print(f"5/6 -> [{lo:.3f}, {hi:.3f}]")      # [0.436, 0.970]
