import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

attempts = [1, 2, 3, 4, 5, 6]
distances = [0.32, 0.35, 0.47, 0.52, 0.41, 0.49]
outcomes = ["Accept", "Accept", "Accept", "Reject", "Reject", "Accept"]

colors = ["#2ca02c" if o == "Accept" else "#d62728" for o in outcomes]

plt.figure(figsize=(8, 4.8), dpi=180)
plt.axhline(0.50, color="#1f77b4", linestyle="--", linewidth=1.8, label="Threshold D = 0.50")
plt.plot(attempts, distances, color="#444444", linewidth=1.2, alpha=0.8)
plt.scatter(attempts, distances, c=colors, s=70, edgecolors="black", linewidths=0.5, zorder=3)

for x, y, o in zip(attempts, distances, outcomes):
    plt.text(x, y + 0.012, o, ha="center", va="bottom", fontsize=8)

plt.title("Face Distance vs Attempt Number", fontsize=12, pad=10)
plt.xlabel("Attempt Number", fontsize=10)
plt.ylabel("Face Distance (D)", fontsize=10)
plt.xticks(attempts)
plt.ylim(0.28, 0.56)
plt.grid(True, linestyle=":", linewidth=0.7, alpha=0.7)

legend_items = [
    Line2D([0], [0], marker="o", color="w", markerfacecolor="#2ca02c", markeredgecolor="black", markersize=7, label="Accept"),
    Line2D([0], [0], marker="o", color="w", markerfacecolor="#d62728", markeredgecolor="black", markersize=7, label="Reject"),
]
leg1 = plt.legend(handles=legend_items, loc="upper left", frameon=True)
plt.gca().add_artist(leg1)
plt.legend(loc="upper right", frameon=True)

plt.tight_layout()
plt.savefig("images/face_distance_vs_attempt.png", bbox_inches="tight")
plt.close()
print("Created: images/face_distance_vs_attempt.png")
