"""Trình nạp đồ thị (Graph Loader) cho Bài toán Antibandwidth.

Hỗ trợ:
- Tệp MatrixMarket (.mtx, .mm, .txt có tiêu đề %%MatrixMarket)
- Định dạng tọa độ không có tiêu đề (nrows ncols nnz theo sau bởi các cặp u v đánh chỉ số từ 1)
  (ví dụ: các bộ dữ liệu benchmark Harwell-Boeing trong data/instance/harwell-boeing/small/)
- Tệp benchmark dạng lưới / mạng (Grid / Mesh) có các dòng chú thích bài toán (ví dụ: data/instance/grids/)
- Tệp cột nén Harwell-Boeing / Rutherford-Boeing (.rb, .rua, .rsa, .hb)
- Tệp danh sách cạnh dạng văn bản đơn giản (.txt, .edges)
"""

from pathlib import Path
from typing import Tuple, Union, Optional, List
import networkx as nx


class GraphLoader:
    """Lớp tiện ích dùng để phân tích cú pháp các tệp đồ thị benchmark thành đối tượng NetworkX Graph."""

    @staticmethod
    def from_matrix_market(filepath: Union[str, Path]) -> nx.Graph:
        """Phân tích tệp Matrix Market (.mtx) thành một đơn đồ thị vô hướng.

        Sử dụng scipy nếu đã cài đặt, nếu không sẽ dùng phương pháp dự phòng bằng Python thuần.
        """
        filepath = Path(filepath)
        if not filepath.exists():
            raise FileNotFoundError(f"Matrix Market file not found: {filepath}")

        try:
            from scipy.io import mmread
            mat = mmread(str(filepath))
            coo = mat.tocoo()
            G = nx.Graph()
            G.add_nodes_from(range(mat.shape[0]))
            for u, v in zip(coo.row, coo.col):
                if u != v:
                    G.add_edge(int(u), int(v))
            return G
        except (ImportError, Exception):
            pass

        return GraphLoader.from_coordinate_format(filepath)

    @staticmethod
    def from_coordinate_format(filepath: Union[str, Path]) -> nx.Graph:
        """Phân tích định dạng tọa độ: các dòng chú thích tùy chọn, tiếp theo là 'nrows ncols nnz', rồi các dòng 'u v' (đánh chỉ số từ 1).

        Phù hợp với các tệp kết xuất bộ dữ liệu Harwell-Boeing (ví dụ: bcsstk01, can___62, các tệp mesh).
        """
        filepath = Path(filepath)
        G = nx.Graph()

        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            lines = [line.strip() for line in f if line.strip()]

        if not lines:
            raise ValueError(f"File {filepath} is empty.")

        line_idx = 0
        num_rows = num_cols = nnz = None
        while line_idx < len(lines):
            line = lines[line_idx]
            if line.startswith("%") or line.startswith("#") or line.lower().startswith("problem"):
                line_idx += 1
                continue

            parts = line.split()
            if len(parts) >= 3:
                try:
                    num_rows = int(parts[0])
                    num_cols = int(parts[1])
                    nnz = int(parts[2])
                    line_idx += 1
                    break
                except ValueError:
                    line_idx += 1
                    continue
            line_idx += 1

        if num_rows is None:
            return GraphLoader.from_edge_list(filepath)

        num_nodes = max(num_rows, num_cols)
        G.add_nodes_from(range(num_nodes))

        for idx in range(line_idx, len(lines)):
            line = lines[idx]
            if line.startswith("%") or line.startswith("#"):
                continue
            parts = line.split()
            if len(parts) >= 2:
                try:
                    u = int(parts[0]) - 1
                    v = int(parts[1]) - 1
                    if u != v and 0 <= u < num_nodes and 0 <= v < num_nodes:
                        G.add_edge(u, v)
                except ValueError:
                    continue

        return G

    @staticmethod
    def from_harwell_boeing(filepath: Union[str, Path]) -> nx.Graph:
        """Phân tích các tệp Harwell-Boeing / Rutherford-Boeing (.rb, .rua, .rsa).

        Xử lý cả định dạng cột nén Harwell-Boeing chuẩn và các tệp kết xuất tọa độ.
        """
        filepath = Path(filepath)
        if not filepath.exists():
            raise FileNotFoundError(f"Harwell-Boeing file not found: {filepath}")

        try:
            from scipy.io import hb_read
            mat = hb_read(str(filepath))
            coo = mat.tocoo()
            G = nx.Graph()
            G.add_nodes_from(range(mat.shape[0]))
            for u, v in zip(coo.row, coo.col):
                if u != v:
                    G.add_edge(int(u), int(v))
            return G
        except (ImportError, Exception):
            pass

        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()

        if len(lines) < 4:
            return GraphLoader.from_coordinate_format(filepath)

        line2_tokens = lines[1].split()
        line3 = lines[2].strip()
        mat_type = line3[:3].upper()
        rest3 = line3[3:].split()
        if len(rest3) >= 3:
            num_rows = int(rest3[0])
            num_cols = int(rest3[1])
            num_entries = int(rest3[2])
        else:
            return GraphLoader.from_coordinate_format(filepath)

        ptrcrd = int(line2_tokens[1]) if len(line2_tokens) > 1 else 0
        indcrd = int(line2_tokens[2]) if len(line2_tokens) > 2 else 0

        curr_line = 4
        if len(lines) > 4 and lines[4].strip().startswith("("):
            curr_line = 5

        colptr = []
        for _ in range(ptrcrd):
            if curr_line < len(lines):
                tokens = lines[curr_line].split()
                colptr.extend([int(t) for t in tokens])
                curr_line += 1

        rowind = []
        for _ in range(indcrd):
            if curr_line < len(lines):
                tokens = lines[curr_line].split()
                rowind.extend([int(t) for t in tokens])
                curr_line += 1

        num_nodes = max(num_rows, num_cols)
        G = nx.Graph()
        G.add_nodes_from(range(num_nodes))

        if len(colptr) >= num_cols + 1 and len(rowind) >= num_entries:
            for j in range(num_cols):
                start = colptr[j] - 1
                end = colptr[j + 1] - 1
                for idx in range(start, min(end, len(rowind))):
                    i = rowind[idx] - 1
                    if i != j and 0 <= i < num_nodes and 0 <= j < num_nodes:
                        G.add_edge(i, j)
        else:
            return GraphLoader.from_coordinate_format(filepath)

        return G

    @staticmethod
    def from_edge_list(filepath: Union[str, Path]) -> nx.Graph:
        """Phân tích tệp văn bản danh sách cạnh đơn giản (các cặp u v phân tách bằng khoảng trắng/tab/dấu phẩy)."""
        filepath = Path(filepath)
        G = nx.Graph()
        raw_edges = []
        node_set = set()

        with open(filepath, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or line.startswith("%") or line.lower().startswith("problem"):
                    continue
                parts = line.replace(",", " ").split()
                if len(parts) >= 2:
                    try:
                        u = int(parts[0])
                        v = int(parts[1])
                        if u != v:
                            raw_edges.append((u, v))
                            node_set.add(u)
                            node_set.add(v)
                    except ValueError:
                        continue

        if not node_set:
            return G

        sorted_nodes = sorted(node_set)
        node_map = {old: new for new, old in enumerate(sorted_nodes)}
        G.add_nodes_from(range(len(sorted_nodes)))
        for u, v in raw_edges:
            G.add_edge(node_map[u], node_map[v])

        return G


def resolve_graph_path(input_str: Union[str, Path], base_dirs: Optional[List[str]] = None) -> Path:
    """Phân giải đường dẫn tệp đồ thị, tự động tìm kiếm bên trong data/ và data/instance/."""
    p = Path(input_str)
    if p.exists() and p.is_file():
        return p

    if base_dirs is None:
        base_dirs = [
            "data/instance/harwell-boeing_v2",
            "data/instance/harwell-boeing/small",
            "data/instance/harwell-boeing",
            "data/instance",
            "data",
            ".",
        ]

    for b in base_dirs:
        base = Path(b)
        if not base.exists():
            continue

        direct = base / input_str
        if direct.exists() and direct.is_file():
            return direct

        for match in base.rglob(f"*{p.name}*"):
            if match.is_file() and (match.name == p.name or match.stem == p.stem):
                return match

    return p


def load_graph(filepath: Union[str, Path]) -> Tuple[nx.Graph, dict]:
    """Nạp tệp đồ thị dựa trên phần mở rộng/nội dung và trả về đồ thị kèm siêu dữ liệu tóm tắt."""
    path = resolve_graph_path(filepath)
    if not path.exists():
        raise FileNotFoundError(f"Graph file not found: {filepath}")

    suffix = path.suffix.lower()

    if suffix in [".mtx", ".mm"]:
        G = GraphLoader.from_matrix_market(path)
    elif suffix in [".rb", ".rua", ".rsa", ".hb"]:
        G = GraphLoader.from_harwell_boeing(path)
    else:
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                header_sample = [f.readline().strip() for _ in range(5)]

            has_mm = any("matrixmarket" in l.lower() for l in header_sample)
            if has_mm:
                G = GraphLoader.from_matrix_market(path)
            else:
                has_size_line = False
                for line in header_sample:
                    if line.startswith("%") or line.startswith("#") or line.lower().startswith("problem"):
                        continue
                    tokens = line.split()
                    if len(tokens) >= 3 and all(t.isdigit() for t in tokens[:3]):
                        has_size_line = True
                        break
                if has_size_line:
                    G = GraphLoader.from_coordinate_format(path)
                else:
                    G = GraphLoader.from_edge_list(path)
        except Exception:
            G = GraphLoader.from_coordinate_format(path)

    mapping = {node: idx for idx, node in enumerate(sorted(G.nodes()))}
    G = nx.relabel_nodes(G, mapping)

    info = {
        "filename": path.name,
        "filepath": str(path.resolve()),
        "num_vertices": G.number_of_nodes(),
        "num_edges": G.number_of_edges(),
        "density": round(nx.density(G), 4) if G.number_of_nodes() > 1 else 0.0,
        "max_degree": max(dict(G.degree()).values()) if G.number_of_nodes() > 0 else 0,
        "min_degree": min(dict(G.degree()).values()) if G.number_of_nodes() > 0 else 0,
    }

    return G, info
