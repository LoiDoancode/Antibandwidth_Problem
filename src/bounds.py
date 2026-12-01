"""Các tiện ích tính Cận dưới (LB) và Cận trên (UB) Cấp 1 (Level-1) cho Bài toán Antibandwidth.

Cung cấp các cận chặt chẽ về mặt toán học với độ phức tạp nhanh O(V^2) / O(V + E):
- Cận trên (UB):
  1. Cận theo bậc lớn nhất: k <= n - Delta(G)
  2. Cận theo bậc nhỏ nhất (khi delta(G) >= 1): k <= floor((n + 1 - delta(G)) / 2)
- Cận dưới (LB):
  Heuristic xây dựng tham lam (greedy) chạy nhanh tạo ra một phép gán nhãn song ánh hợp lệ
  và đánh giá chính xác khoảng cách cạnh nhỏ nhất của nó.
"""

from typing import Any, Dict, List, Optional
import networkx as nx


def compute_upper_bound(graph: nx.Graph) -> int:
    """Tính cận trên Cấp 1 (Level-1) chặt chẽ về mặt toán học cho B*(G).

    Args:
        graph: Đồ thị vô hướng NetworkX.

    Returns:
        Số nguyên cận trên UB >= B*(G).
    """
    n = graph.number_of_nodes()
    if n <= 1:
        return 0

    degrees = [sum(1 for u in graph.neighbors(v) if u != v) for v in graph.nodes()]
    max_deg = max(degrees, default=0)
    min_deg = min(degrees, default=0)

    if max_deg == 0:
        return n - 1

    ub = n - max_deg
    if min_deg >= 1:
        ub = min(ub, (n + 1 - min_deg) // 2)

    return max(1, min(ub, n - 1))


def compute_greedy_lower_bound(graph: nx.Graph) -> Dict[str, Any]:
    """Tính cận dưới Cấp 1 (Level-1) hợp lệ và phép gán nhãn khả thi bằng heuristic tham lam.

    Đặt lần lượt từng đỉnh theo thứ tự bậc giảm dần. Đỉnh trụ (pivot) có bậc cao nhất
    được đặt tại vị trí 1 (thỏa mãn ràng buộc phá vỡ đối xứng phản chiếu), và mỗi đỉnh
    còn lại được đặt vào vị trí khả dụng sao cho cực đại hóa khoảng cách nhỏ nhất tới
    các đỉnh láng giềng đã được đặt trước đó.

    Args:
        graph: Đồ thị vô hướng NetworkX.

    Returns:
        Dict gồm các khóa:
        - lb: Cận dưới hợp lệ (khoảng cách cạnh nhỏ nhất của phép gán nhãn tham lam)
        - labeling: Ánh xạ song ánh hợp lệ {node: position in 1..n}
    """
    n = graph.number_of_nodes()
    nodes = list(graph.nodes())
    if n == 0:
        return {"lb": 0, "labeling": {}}
    if n == 1:
        return {"lb": 0, "labeling": {nodes[0]: 1}}

    edges = [(u, v) for u, v in graph.edges() if u != v]
    if not edges:
        return {"lb": n - 1, "labeling": {v: i + 1 for i, v in enumerate(nodes)}}

    deg_map = {v: sum(1 for u in graph.neighbors(v) if u != v) for v in nodes}
    ordered_nodes = sorted(nodes, key=lambda v: deg_map[v], reverse=True)

    available: List[int] = list(range(1, n + 1))
    labeling: Dict[Any, int] = {}

    pivot = ordered_nodes[0]
    labeling[pivot] = available.pop(0)

    pick_left = False
    for u in ordered_nodes[1:]:
        placed_neighbors = [labeling[v] for v in graph.neighbors(u) if v != u and v in labeling]
        if not placed_neighbors:
            chosen_idx = 0 if pick_left else len(available) - 1
            pick_left = not pick_left
            labeling[u] = available.pop(chosen_idx)
            continue

        best_idx = 0
        best_score = (-1, -1)
        for idx, pos in enumerate(available):
            min_d = min(abs(pos - pv) for pv in placed_neighbors)
            total_d = sum(abs(pos - pv) for pv in placed_neighbors)
            score = (min_d, total_d)
            if score > best_score:
                best_score = score
                best_idx = idx

        labeling[u] = available.pop(best_idx)

    lb = min(abs(labeling[u] - labeling[v]) for u, v in edges)
    return {"lb": lb, "labeling": labeling}


def compute_level1_bounds(graph: nx.Graph) -> Dict[str, Any]:
    """Tính cả LB Cấp 1 (kèm phép gán nhãn khả thi) và UB cho đồ thị G.

    Returns:
        Dict gồm các khóa: 'lb', 'ub', 'lb_labeling'.
    """
    ub = compute_upper_bound(graph)
    greedy = compute_greedy_lower_bound(graph)
    lb = min(greedy["lb"], ub)
    return {
        "lb": lb,
        "ub": ub,
        "lb_labeling": greedy["labeling"],
    }
