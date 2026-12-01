"""Trình giải Lập trình Ràng buộc (CP) cho Bài toán Antibandwidth sử dụng Google OR-Tools CP-SAT.

Cài đặt mô hình lập trình ràng buộc chính xác:
- Các biến nguyên pos[v] thuộc {1, ..., n} biểu diễn vị trí của mỗi đỉnh v trong V.
- Ràng buộc toàn cục AllDifferent: AddAllDifferent([pos[v] for v in V]).
- Ràng buộc khoảng cách tuyệt đối cho mọi cạnh (u, v) trong E: |pos[u] - pos[v]| >= k.
- Ràng buộc phá vỡ đối xứng: pos[v0] <= ceil(n / 2) với đỉnh trụ v0 = argmax deg(v).
- Hai chế độ hoạt động:
  1. Giải bài toán quyết định: check_sat(k) để xác định ABP(G, k) có khả thi hay không.
  2. Tối ưu hóa trực tiếp: solve() để cực đại hóa k = min_{(u, v) in E} |pos[u] - pos[v]|.
"""

import math
import time
from typing import Dict, List, Optional, Tuple, Any
import networkx as nx

from .bounds import compute_level1_bounds

try:
    from ortools.sat.python import cp_model
    HAS_ORTOOLS = True
except ImportError:
    HAS_ORTOOLS = False


class AntibandwidthCPSolver:
    """Giải Bài toán Antibandwidth (ABP) bằng Google OR-Tools CP-SAT."""

    def __init__(
        self,
        graph: nx.Graph,
        break_symmetry: bool = True,
        time_limit_seconds: Optional[float] = None,
        num_workers: int = 4,
        verbose: bool = False,
    ):
        """
        Args:
            graph: Đồ thị vô hướng NetworkX với các đỉnh 0..n-1.
            break_symmetry: Nếu True, giới hạn đỉnh có bậc cao nhất ở pos <= ceil(n / 2).
            time_limit_seconds: Thời gian giải tối đa cho mỗi lần gọi.
            num_workers: Số luồng tìm kiếm song song cho bộ giải CP-SAT.
            verbose: Bật ghi log chi tiết quá trình tìm kiếm của bộ giải.
        """
        if not HAS_ORTOOLS:
            raise ImportError(
                "Google OR-Tools is required for AntibandwidthCPSolver. Run: pip install ortools"
            )

        self.graph = graph
        self.n = graph.number_of_nodes()
        self.m = graph.number_of_edges()
        self.break_symmetry = break_symmetry
        self.time_limit_seconds = time_limit_seconds
        self.num_workers = num_workers
        self.verbose = verbose

        if self.n > 0:
            degrees = dict(self.graph.degree())
            self.pivot_vertex = max(degrees.keys(), key=lambda v: degrees[v])
        else:
            self.pivot_vertex = None

    def check_sat(self, target_k: int) -> Tuple[bool, Optional[Dict[int, int]], float, int]:
        """Giải bài toán quyết định ABP(G, target_k) bằng CP-SAT.

        Returns:
            (is_feasible, labeling, elapsed_seconds, num_constraints)
        """
        n = self.n
        if n <= 1:
            return True, {0: 1} if n == 1 else {}, 0.0, 0

        model = cp_model.CpModel()
        pos_vars = {v: model.NewIntVar(1, n, f"pos_{v}") for v in self.graph.nodes()}

        model.AddAllDifferent(list(pos_vars.values()))
        num_constraints = 1

        for u, v in self.graph.edges():
            diff = model.NewIntVar(-(n - 1), n - 1, f"diff_{u}_{v}")
            model.Add(diff == pos_vars[u] - pos_vars[v])
            abs_diff = model.NewIntVar(0, n - 1, f"abs_diff_{u}_{v}")
            model.AddAbsEquality(abs_diff, diff)
            model.Add(abs_diff >= target_k)
            num_constraints += 3

        if self.break_symmetry and self.pivot_vertex is not None:
            half = (n + 1) // 2
            model.Add(pos_vars[self.pivot_vertex] <= half)
            num_constraints += 1

        solver = cp_model.CpSolver()
        if self.num_workers > 1:
            solver.parameters.num_workers = self.num_workers
        if self.time_limit_seconds:
            solver.parameters.max_time_in_seconds = self.time_limit_seconds
        solver.parameters.log_search_progress = self.verbose

        t0 = time.perf_counter()
        status = solver.Solve(model)
        elapsed = time.perf_counter() - t0

        is_sat = status in (cp_model.OPTIMAL, cp_model.FEASIBLE)
        labeling = None
        if is_sat:
            labeling = {v: int(solver.Value(pos_vars[v])) for v in self.graph.nodes()}

        return is_sat, labeling, elapsed, num_constraints

    def verify_solution(
        self, labeling: Optional[Dict[int, int]], expected_k: int
    ) -> Tuple[bool, int, Optional[str]]:
        """Kiểm chứng phép gán nhãn cho trước có phải là hoán vị hợp lệ và đạt khoảng cách nhỏ nhất >= expected_k hay không.

        Returns:
            (is_valid, actual_min_dist, error_message)
        """
        n = self.n
        if labeling is None:
            return False, 0, "No labeling provided (None)"

        positions = list(labeling.values())
        if len(positions) != n or sorted(positions) != list(range(1, n + 1)):
            return False, 0, f"Labeling is not a valid permutation of 1..{n}"

        min_dist = n
        for u, v in self.graph.edges():
            dist = abs(labeling[u] - labeling[v])
            if dist < min_dist:
                min_dist = dist
            if dist < expected_k:
                return (
                    False,
                    dist,
                    f"Edge ({u}, {v}) violated distance: |{labeling[u]} - {labeling[v]}| = {dist} < {expected_k}",
                )

        return True, min_dist, None

    def solve(self, method: str = "direct_optimize", use_bounds: bool = True) -> Dict[str, Any]:
        """Tìm giá trị Antibandwidth tối ưu B*(G).

        Args:
            method: 'direct_optimize' (cực đại hóa hàm mục tiêu trực tiếp trong CP-SAT) hoặc 'binary_search'.
            use_bounds: Sử dụng LB Cấp 1 (tham lam) và UB (cận theo bậc) để thu hẹp không gian tìm kiếm.

        Returns:
            Dictionary chứa:
            - optimal_k: Giá trị antibandwidth tối ưu
            - labeling: Ánh xạ đỉnh sang vị trí tốt nhất
            - total_time: Tổng thời gian thực thi (giây)
            - iterations: Lịch sử các bước tìm kiếm
            - verified: Giá trị boolean kết quả kiểm chứng
        """
        n = self.n
        m = self.m

        if n <= 1:
            return {
                "optimal_k": 0,
                "labeling": {0: 1} if n == 1 else {},
                "total_time": 0.0,
                "iterations": [],
                "verified": True,
            }

        if m == 0:
            labeling = {i: i + 1 for i in range(n)}
            return {
                "optimal_k": n - 1,
                "labeling": labeling,
                "total_time": 0.0,
                "iterations": [],
                "verified": True,
            }

        if method == "binary_search":
            return self._solve_binary_search(use_bounds=use_bounds)
        else:
            return self._solve_direct_optimize(use_bounds=use_bounds)

    def _solve_direct_optimize(self, use_bounds: bool = True) -> Dict[str, Any]:
        """Giải ABP bằng phương pháp cực đại hóa trực tiếp hàm mục tiêu trong CP-SAT."""
        n = self.n
        if use_bounds:
            bounds = compute_level1_bounds(self.graph)
            k_lower, k_upper = bounds["lb"], bounds["ub"]
            lb_labeling = bounds["lb_labeling"]
            if k_lower == k_upper:
                verified, _, _ = self.verify_solution(lb_labeling, k_lower)
                return {
                    "optimal_k": k_lower,
                    "labeling": lb_labeling,
                    "total_time": 0.0,
                    "iterations": [],
                    "verified": verified,
                    "lb": k_lower,
                    "ub": k_upper,
                }
        else:
            k_lower = 1
            k_upper = n - 1 if n >= 2 else 1
            lb_labeling = None

        model = cp_model.CpModel()
        pos_vars = {v: model.NewIntVar(1, n, f"pos_{v}") for v in self.graph.nodes()}
        model.AddAllDifferent(list(pos_vars.values()))

        k_var = model.NewIntVar(k_lower, k_upper, "k_antibandwidth")

        total_constraints = 1
        for u, v in self.graph.edges():
            diff = model.NewIntVar(-(n - 1), n - 1, f"diff_{u}_{v}")
            model.Add(diff == pos_vars[u] - pos_vars[v])
            abs_diff = model.NewIntVar(0, n - 1, f"abs_diff_{u}_{v}")
            model.AddAbsEquality(abs_diff, diff)
            model.Add(abs_diff >= k_var)
            total_constraints += 3

        if self.break_symmetry and self.pivot_vertex is not None:
            half = (n + 1) // 2
            model.Add(pos_vars[self.pivot_vertex] <= half)
            total_constraints += 1

        model.Maximize(k_var)

        if lb_labeling is not None:
            for v, pos in lb_labeling.items():
                model.AddHint(pos_vars[v], pos)
            model.AddHint(k_var, k_lower)

        solver = cp_model.CpSolver()
        if self.num_workers > 1:
            solver.parameters.num_workers = self.num_workers
        if self.time_limit_seconds:
            solver.parameters.max_time_in_seconds = self.time_limit_seconds
        solver.parameters.log_search_progress = self.verbose

        t0 = time.perf_counter()
        status = solver.Solve(model)
        elapsed = time.perf_counter() - t0

        if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            best_k = int(solver.Value(k_var))
            labeling = {v: int(solver.Value(pos_vars[v])) for v in self.graph.nodes()}
            verified, min_dist, _ = self.verify_solution(labeling, best_k)
        elif lb_labeling is not None:
            best_k = k_lower
            labeling = lb_labeling
            verified, _, _ = self.verify_solution(labeling, best_k)
        else:
            best_k = 1
            labeling = {v: i + 1 for i, v in enumerate(self.graph.nodes())}
            verified, _, _ = self.verify_solution(labeling, 1)

        iterations = [{
            "k": best_k,
            "sat": status in (cp_model.OPTIMAL, cp_model.FEASIBLE),
            "time": elapsed,
            "clauses": total_constraints,
        }]

        return {
            "optimal_k": best_k,
            "labeling": labeling,
            "total_time": elapsed,
            "iterations": iterations,
            "verified": verified,
            "lb": k_lower,
            "ub": k_upper,
        }

    def _solve_binary_search(self, use_bounds: bool = True) -> Dict[str, Any]:
        """Giải ABP bằng tìm kiếm nhị phân trên các giá trị mục tiêu k."""
        n = self.n
        if use_bounds:
            bounds = compute_level1_bounds(self.graph)
            lb = bounds["lb"]
            ub = bounds["ub"]
            low = lb + 1
            high = ub
            best_k = lb
            best_labeling = bounds["lb_labeling"]
        else:
            lb = 1
            ub = n - 1 if n >= 2 else 1
            low = 1
            high = ub
            best_k = 1
            best_labeling = None

        iterations = []
        total_start = time.perf_counter()

        while low <= high:
            mid = (low + high) // 2
            is_sat, labeling, solve_time, n_constraints = self.check_sat(mid)
            iterations.append({
                "k": mid,
                "sat": is_sat,
                "time": solve_time,
                "clauses": n_constraints,
            })
            if is_sat:
                best_k = mid
                best_labeling = labeling
                low = mid + 1
            else:
                high = mid - 1

        total_elapsed = time.perf_counter() - total_start
        if best_labeling is None:
            best_labeling = {v: i + 1 for i, v in enumerate(self.graph.nodes())}
            best_k = 1

        verified, _, _ = self.verify_solution(best_labeling, best_k)

        return {
            "optimal_k": best_k,
            "labeling": best_labeling,
            "total_time": total_elapsed,
            "iterations": iterations,
            "verified": verified,
            "lb": lb,
            "ub": ub,
        }

