"""Bộ giải cho Bài toán Antibandwidth sử dụng SAT và Tìm kiếm Nhị phân / Tịnh tiến.

Điều phối quá trình mã hóa SAT (Direct Encoding / Staircase SCL Encoding) và tìm kiếm
để tìm giá trị Antibandwidth tối ưu B*(G) = max_f min_{(u, v) in E} |f(u) - f(v)|.
Hỗ trợ bộ giải PySAT nội bộ (CaDiCaL 1.5.3) và các bộ giải ngoài (Kissat).
"""

import os
import subprocess
import tempfile
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple, Any
from pathlib import Path
import networkx as nx

from .bounds import compute_level1_bounds
from .sat_encoder import AntibandwidthSATEncoder
from .scl_encoder import AntibandwidthSCLEncoder

try:
    from pysat.solvers import Solver as PySATSolver
    HAS_PYSAT = True
except ImportError:
    HAS_PYSAT = False


class AntibandwidthSolver:
    """Giải Bài toán Antibandwidth (ABP) bằng Tìm kiếm Nhị phân dựa trên SAT."""

    def __init__(
        self,
        graph: nx.Graph,
        solver_name: str = "cadical153",
        encoding: str = "direct",
        amo_encoding: str = "pairwise",
        break_symmetry: bool = True,
        external_solver: Optional[str] = None,
        verbose: bool = True,
        time_limit_seconds: Optional[float] = None,
        on_clauses_generated: Optional[Callable[[int], None]] = None,
        on_best_found: Optional[Callable[[int, Dict[int, int], int], None]] = None,
    ):
        """
        Args:
            graph: Đồ thị vô hướng với các đỉnh 0..n-1.
            solver_name: Tên bộ giải PySAT (mặc định: 'cadical153').
            encoding: 'direct' (Direct Encoding) hoặc 'scl' (Staircase SCL Encoding).
            amo_encoding: Phương pháp mã hóa AMO cho Direct Encoding ('pairwise', 'seqcounter',
                          'commander', 'totalizer', 'ladder', 'bitwise').
            break_symmetry: Bật các ràng buộc phá đối xứng.
            external_solver: Đường dẫn / lệnh thực thi bộ giải SAT ngoài (ví dụ: 'kissat').
            verbose: In tiến trình giải từng bước.
            time_limit_seconds: Tổng thời gian thực thi tối đa tính bằng giây.
        """
        self.graph = graph
        self.n = graph.number_of_nodes()
        self.solver_name = solver_name
        self.encoding = encoding.lower()
        self.amo_encoding = amo_encoding.lower()
        self.break_symmetry = break_symmetry
        self.external_solver = external_solver
        self.verbose = verbose
        self.time_limit_seconds = time_limit_seconds
        self.on_clauses_generated = on_clauses_generated
        self.on_best_found = on_best_found

        if self.encoding in ("scl", "staircase"):
            self.encoder = AntibandwidthSCLEncoder(graph, break_symmetry=break_symmetry)
        else:
            self.encoder = AntibandwidthSATEncoder(
                graph,
                break_symmetry=break_symmetry,
                amo_encoding=self.amo_encoding,
            )

    def check_sat_pysat(self, cnf, time_limit: Optional[float] = None) -> Tuple[bool, Optional[List[int]], float]:
        """Giải CNF bằng backend PySAT với tùy chọn hỗ trợ giới hạn thời gian."""
        if not HAS_PYSAT:
            raise RuntimeError(
                "python-sat (pysat) is not installed. Please run: pip install python-sat"
            )
        start_time = time.perf_counter()
        is_sat = False
        model = None

        with PySATSolver(name=self.solver_name, bootstrap_with=cnf.clauses) as s:
            if time_limit is not None and time_limit > 0:
                timer = threading.Timer(time_limit, s.interrupt)
                timer.start()
                try:
                    res = s.solve_limited(expect_interrupt=True)
                except NotImplementedError:
                    timer.cancel()
                    res = s.solve()
                finally:
                    timer.cancel()
                    try:
                        s.clear_interrupt()
                    except NotImplementedError:
                        pass

                if res is None:
                    raise TimeoutError(
                        f"PySAT solver '{self.solver_name}' exceeded time limit ({time_limit:.2f}s)"
                    )
                if res:
                    is_sat = True
                    model = s.get_model()
            else:
                if s.solve():
                    is_sat = True
                    model = s.get_model()

        elapsed = time.perf_counter() - start_time
        return is_sat, model, elapsed

    def check_sat_external(self, cnf, solver_cmd: str, time_limit: Optional[float] = None) -> Tuple[bool, Optional[List[int]], float]:
        """Giải CNF bằng tệp thực thi bộ giải SAT ngoài (ví dụ: Kissat, CaDiCaL CLI).

        Xuất CNF ra tệp DIMACS tạm thời, gọi tệp thực thi và phân tích kết quả đầu ra DIMACS.
        """
        start_time = time.perf_counter()

        with tempfile.NamedTemporaryFile(suffix=".cnf", delete=False, mode="w", encoding="utf-8") as tmp:
            tmp_path = tmp.name
            if hasattr(cnf, "to_dimacs"):
                tmp.write(cnf.to_dimacs())
            else:
                num_vars = getattr(cnf, "nv", self.n * self.n)
                tmp.write(f"p cnf {num_vars} {len(cnf.clauses)}\n")
                for c in cnf.clauses:
                    tmp.write(" ".join(map(str, c)) + " 0\n")

        is_sat = None
        model = []

        try:
            proc = subprocess.run(
                [solver_cmd, tmp_path],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
                timeout=time_limit,
            )
            output = proc.stdout

            if proc.returncode not in (0, 10, 20):
                diagnostic = proc.stderr.strip() or output.strip() or "no diagnostic output"
                raise RuntimeError(
                    f"External solver '{solver_cmd}' failed with exit code {proc.returncode}: {diagnostic}"
                )

            for line in output.splitlines():
                parts = line.split()
                if not parts:
                    continue
                status = None
                if parts in (["s", "SATISFIABLE"], ["SATISFIABLE"]):
                    status = True
                elif parts in (["s", "UNSATISFIABLE"], ["UNSATISFIABLE"]):
                    status = False
                elif parts in (["s", "UNKNOWN"], ["UNKNOWN"]):
                    raise RuntimeError(f"External solver '{solver_cmd}' returned UNKNOWN; no SAT/UNSAT conclusion is available.")
                elif parts[0] == "v":
                    try:
                        lits = [int(tok) for tok in parts[1:]]
                    except ValueError as exc:
                        raise RuntimeError(f"External solver '{solver_cmd}' returned an invalid model: {line.strip()}") from exc
                    model.extend(lit for lit in lits if lit != 0)

                if status is not None:
                    if is_sat is not None and is_sat != status:
                        raise RuntimeError(f"External solver '{solver_cmd}' returned conflicting SAT/UNSAT statuses.")
                    is_sat = status

            if is_sat is None:
                raise RuntimeError(f"External solver '{solver_cmd}' did not report a SATISFIABLE or UNSATISFIABLE status.")
            expected_code = 10 if is_sat else 20
            if proc.returncode not in (0, expected_code):
                raise RuntimeError(
                    f"External solver '{solver_cmd}' returned exit code {proc.returncode} inconsistent with its status."
                )
            if is_sat and getattr(cnf, "nv", self.n * self.n) > 0 and not model:
                raise RuntimeError(f"External solver '{solver_cmd}' reported SATISFIABLE without a model.")

        except subprocess.TimeoutExpired:
            raise TimeoutError(f"External solver '{solver_cmd}' exceeded time limit ({time_limit:.2f}s)")
        except OSError as exc:
            raise RuntimeError(f"External solver '{solver_cmd}' could not be started: {exc}") from exc
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

        elapsed = time.perf_counter() - start_time
        return is_sat, (model if is_sat else None), elapsed

    def check_sat(self, k: int, time_limit: Optional[float] = None) -> Tuple[bool, Optional[Dict[int, int]], float, int]:
        """Kiểm tra xem có tồn tại phép gán nhãn hợp lệ với antibandwidth >= k hay không.

        Returns:
            (is_sat, labeling_dict, solve_time_seconds, num_clauses)
        """
        cnf = self.encoder.encode(k)
        num_clauses = len(cnf.clauses)
        if self.on_clauses_generated is not None:
            self.on_clauses_generated(num_clauses)

        if self.external_solver:
            is_sat, model, elapsed = self.check_sat_external(cnf, self.external_solver, time_limit=time_limit)
        else:
            is_sat, model, elapsed = self.check_sat_pysat(cnf, time_limit=time_limit)

        labeling = None
        if is_sat and model:
            labeling = self.encoder.decode_model(model)

        return is_sat, labeling, elapsed, num_clauses

    def verify_solution(self, labeling: Dict[int, int], expected_k: int) -> Tuple[bool, int, Optional[str]]:
        """Kiểm tra tính hợp lệ của phép gán nhãn và xác nhận khoảng cách tối thiểu đạt được >= expected_k.

        Returns:
            (is_valid, actual_min_dist, error_message)
        """
        n = self.n
        positions = list(labeling.values())
        if len(positions) != n or sorted(positions) != list(range(1, n + 1)):
            return False, 0, f"Labeling is not a valid permutation of 1..{n}"

        min_dist = n
        for u, v in self.graph.edges():
            dist = abs(labeling[u] - labeling[v])
            if dist < min_dist:
                min_dist = dist
            if dist < expected_k:
                return False, dist, f"Edge ({u}, {v}) violated constraint: |{labeling[u]} - {labeling[v]}| = {dist} < {expected_k}"

        return True, min_dist, None

    def solve(self, method: str = "binary_search", use_bounds: bool = True) -> Dict[str, Any]:
        """Tìm giá trị Antibandwidth tối ưu B*(G).

        Args:
            method: 'binary_search', 'linear_search', hoặc 'incremental'.
            use_bounds: Sử dụng cận dưới LB (tham lam) và cận trên UB (cận bậc) Mức-1 để thu hẹp khoảng tìm kiếm.

        Returns:
            Từ điển chứa:
            - optimal_k: Giá trị antibandwidth tối ưu
            - labeling: Ánh xạ đỉnh sang vị trí tốt nhất
            - total_time: Tổng thời gian thực thi (giây)
            - iterations: Danh sách lịch sử tìm kiếm theo từng giá trị k
            - verified: Kết quả kiểm chứng dạng boolean
        """
        supported_methods = ("binary_search", "linear_search", "incremental")
        if method not in supported_methods:
            raise ValueError(
                f"Unsupported search method '{method}'. "
                f"Choose from: {', '.join(supported_methods)}"
            )

        n = self.n
        m = self.graph.number_of_edges()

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

        if use_bounds:
            bounds = compute_level1_bounds(self.graph)
            lb = bounds["lb"]
            ub = bounds["ub"]
            best_k = lb
            best_labeling = bounds["lb_labeling"]
            low = lb + 1
            high = ub
            if self.on_best_found and best_labeling is not None:
                self.on_best_found(best_k, best_labeling, 0)
        else:
            lb = 1
            ub = n - 1
            low = 1
            high = n - 1
            best_k = 1
            best_labeling = None

        iterations = []
        total_start = time.perf_counter()

        solver_display = self.external_solver or self.solver_name
        if self.verbose:
            print(f"\n[ABP Solver] Nodes: {n}, Edges: {m}", flush=True)
            print(f"[ABP Solver] Encoding: {self.encoding.upper()}, Symmetry Breaking: {self.break_symmetry}", flush=True)
            if use_bounds:
                print(f"[ABP Solver] Level-1 Bounds: LB={lb}, UB={ub} -> search k in [{low}, {high}] ({method.upper()}, {solver_display})", flush=True)
            else:
                print(f"[ABP Solver] Search space: k in [{low}, {high}] using {method.upper()} with {solver_display}", flush=True)
            print("-" * 65, flush=True)
            print(f"{'Target k':>10} | {'Status':>8} | {'Clauses':>10} | {'Time (s)':>10}", flush=True)
            print("-" * 65, flush=True)

        timed_out = False
        if method == "binary_search":
            while low <= high:
                mid = (low + high) // 2

                remaining_time = None
                if self.time_limit_seconds is not None:
                    elapsed_so_far = time.perf_counter() - total_start
                    remaining_time = self.time_limit_seconds - elapsed_so_far
                    if remaining_time <= 0:
                        timed_out = True
                        if self.verbose:
                            print(f"[ABP Solver] Timeout reached ({self.time_limit_seconds:.1f}s)! Stopping search.", flush=True)
                        break

                try:
                    is_sat, labeling, solve_time, num_clauses = self.check_sat(mid, time_limit=remaining_time)
                except TimeoutError:
                    timed_out = True
                    if self.verbose:
                        print(f"{mid:>10} | {'TIMEOUT':>8} | {'-':>10} | {remaining_time:>10.4f}", flush=True)
                    break

                status_str = "SAT" if is_sat else "UNSAT"
                iterations.append({
                    "k": mid,
                    "sat": is_sat,
                    "time": solve_time,
                    "clauses": num_clauses,
                })

                if self.verbose:
                    print(f"{mid:>10} | {status_str:>8} | {num_clauses:>10} | {solve_time:>10.4f}", flush=True)

                if is_sat:
                    best_k = mid
                    best_labeling = labeling
                    if self.on_best_found and best_labeling is not None:
                        self.on_best_found(best_k, best_labeling, sum(it["clauses"] for it in iterations))
                    low = mid + 1
                else:
                    high = mid - 1

        elif method == "linear_search":
            for k in range(high, low - 1, -1):
                remaining_time = None
                if self.time_limit_seconds is not None:
                    elapsed_so_far = time.perf_counter() - total_start
                    remaining_time = self.time_limit_seconds - elapsed_so_far
                    if remaining_time <= 0:
                        timed_out = True
                        if self.verbose:
                            print(f"[ABP Solver] Timeout reached ({self.time_limit_seconds:.1f}s)! Stopping search.", flush=True)
                        break

                try:
                    is_sat, labeling, solve_time, num_clauses = self.check_sat(k, time_limit=remaining_time)
                except TimeoutError:
                    timed_out = True
                    if self.verbose:
                        print(f"{k:>10} | {'TIMEOUT':>8} | {'-':>10} | {remaining_time:>10.4f}", flush=True)
                    break

                status_str = "SAT" if is_sat else "UNSAT"
                iterations.append({
                    "k": k,
                    "sat": is_sat,
                    "time": solve_time,
                    "clauses": num_clauses,
                })

                if self.verbose:
                    print(f"{k:>10} | {status_str:>8} | {num_clauses:>10} | {solve_time:>10.4f}", flush=True)

                if is_sat:
                    best_k = k
                    best_labeling = labeling
                    break

        elif method == "incremental":
            for k in range(low, high + 1):
                remaining_time = None
                if self.time_limit_seconds is not None:
                    elapsed_so_far = time.perf_counter() - total_start
                    remaining_time = self.time_limit_seconds - elapsed_so_far
                    if remaining_time <= 0:
                        timed_out = True
                        if self.verbose:
                            print(f"[ABP Solver] Timeout reached ({self.time_limit_seconds:.1f}s)! Stopping search.", flush=True)
                        break

                try:
                    is_sat, labeling, solve_time, num_clauses = self.check_sat(k, time_limit=remaining_time)
                except TimeoutError:
                    timed_out = True
                    if self.verbose:
                        print(f"{k:>10} | {'TIMEOUT':>8} | {'-':>10} | {remaining_time:>10.4f}", flush=True)
                    break

                status_str = "SAT" if is_sat else "UNSAT"
                iterations.append({
                    "k": k,
                    "sat": is_sat,
                    "time": solve_time,
                    "clauses": num_clauses,
                })

                if self.verbose:
                    print(f"{k:>10} | {status_str:>8} | {num_clauses:>10} | {solve_time:>10.4f}", flush=True)

                if is_sat:
                    best_k = k
                    best_labeling = labeling
                    if self.on_best_found and best_labeling is not None:
                        self.on_best_found(best_k, best_labeling, sum(it["clauses"] for it in iterations))
                else:
                    break

        total_time = time.perf_counter() - total_start

        is_valid, actual_min, err = (True, best_k, None)
        if best_labeling:
            is_valid, actual_min, err = self.verify_solution(best_labeling, best_k)

        if self.verbose:
            print("-" * 65)
            print(f"[ABP Solver] Optimal Antibandwidth B*(G) = {best_k}{' (TIMED OUT)' if timed_out else ''}")
            print(f"[ABP Solver] Total time: {total_time:.4f}s (Verified: {'PASSED' if is_valid else f'FAILED: {err}'})\n")

        return {
            "optimal_k": best_k,
            "labeling": best_labeling,
            "total_time": total_time,
            "iterations": iterations,
            "verified": is_valid,
            "actual_min_dist": actual_min,
            "error": err,
            "timed_out": timed_out,
            "lb": lb,
            "ub": ub,
        }

    def solve_binary_search(self) -> Tuple[int, Optional[Dict[int, int]], float]:
        """Phương thức tiện ích: chạy tìm kiếm nhị phân và trả về (optimal_k, best_labeling, total_time)."""
        res = self.solve(method="binary_search")
        return res["optimal_k"], res["labeling"], res["total_time"]

    def solve_linear_search(self) -> Tuple[int, Optional[Dict[int, int]], float]:
        """Phương thức tiện ích: chạy tìm kiếm tuyến tính và trả về (optimal_k, best_labeling, total_time)."""
        res = self.solve(method="linear_search")
        return res["optimal_k"], res["labeling"], res["total_time"]
