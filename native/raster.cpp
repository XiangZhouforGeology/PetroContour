// Four-connected components in scanline order, matching core._trace_spans.
// The C++ side owns no GUI objects or project state. It produces pixel-edge
// rings and (within a caller-specified byte budget) the original local masks.
#include <pybind11/numpy.h>
#include <pybind11/pybind11.h>
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <limits>
#include <stdexcept>
#include <utility>
#include <vector>

namespace py = pybind11;
namespace {
using Byte = std::uint8_t;
struct Run {
    int row, left, right, parent, area, next = -1;
};
using Runs = std::vector<Run>;
struct Point { int x, y; };
struct Ring {
    std::vector<Point> corners;
    std::int64_t twice_area = 0;
};
struct Blob {
    int x, y, w, h;
    std::vector<Byte> pixels;
    std::vector<Ring> rings;
};

int root(Runs& runs, int pos) {
    while (runs[pos].parent != pos) {
        runs[pos].parent = runs[runs[pos].parent].parent;
        pos = runs[pos].parent;
    }
    return pos;
}

void scan(Runs& runs, const Byte* pixels, int w, int y, int& previous) {
    int first = static_cast<int>(runs.size()), j = previous;
    for (int x = 0; x < w;) {
        if (!pixels[x]) { ++x; continue; }
        int left = x;
        while (x < w && pixels[x]) ++x;
        int index = static_cast<int>(runs.size());
        runs.push_back({y, left, x, index, x-left});
        while (j < first && runs[j].right <= left) ++j;
        for (int k = j; k < first && runs[k].left < x; ++k) {
            int a = root(runs, k), b = root(runs, index);
            if (a == b) continue;
            // Keep the first pixel as root. Corner-only contact is not an overlap.
            if (a > b) std::swap(a,b);
            runs[b].parent = a;
            runs[a].area += runs[b].area;
        }
    }
    previous = first;
}

// Outgoing edges in clockwise order E S W N. At a saddle the right turn
// wins, as in the reference implementation. Visit north faces first to
// keep the first vertex, winding and ordering of holes exactly reproducible.
void trace(Blob& blob) {
    const int w=blob.w, h=blob.h;
    const std::size_t stride = static_cast<std::size_t>(w)+1;
    std::vector<Byte> edges(stride*(h+1ULL));
    std::vector<std::size_t> starts;
    auto edge = [&](std::size_t vertex, int dir) {
        if (!edges[vertex]) starts.push_back(vertex);
        edges[vertex] |= static_cast<Byte>(1 << dir);
    };
    const auto& p=blob.pixels;
    for (int d=0; d<4; ++d) {
        for (int y=0; y<h; ++y) {
            std::size_t v=y*stride;
            for (int x=0, i=y*w; x<w; ++x,++i,++v) {
                if (!p[i]) continue;
                if (d==0 && (!y || !p[i-w])) edge(v,0);
                if (d==1 && (x+1==w || !p[i+1])) edge(v+1,1);
                if (d==2 && (y+1==h || !p[i+w])) edge(v+stride+1,2);
                if (d==3 && (!x || !p[i-1])) edge(v+stride,3);
            }
        }
    }
    const std::array<int,4> dx{1,0,-1,0}, dy{0,1,0,-1};
    for (auto start: starts) {
        while (edges[start]) {
            auto v=start;
            int x=static_cast<int>(v%stride), y=static_cast<int>(v/stride);
            Ring ring;
            int previous=-1, first=-1;
            do {
                Byte available=edges[v];
                int dir=-1;
                if (previous<0) {
                    for (int k=3;k>=0;--k) if (available & (1<<k)) { dir=k; break; }
                    first=dir;
                } else {
                    for (int turn: {1,0,3,2}) {
                        int k=(previous+turn)&3;
                        if (available & (1<<k)) { dir=k; break; }
                    }
                }
                if (dir<0) throw std::runtime_error("Open pixel boundary");
                if (dir!=previous) ring.corners.push_back({x+blob.x,y+blob.y});
                edges[v] &= static_cast<Byte>(~(1<<dir));
                ring.twice_area += x*dy[dir]-y*dx[dir];
                previous=dir;
                x+=dx[dir]; y+=dy[dir];
                v=y*stride+x;
            } while (v!=start);
            if (first==previous) ring.corners.erase(ring.corners.begin());
            if (ring.corners.size()<4) throw std::runtime_error("Empty pixel boundary");
            blob.rings.push_back(std::move(ring));
        }
    }
    std::stable_sort(blob.rings.begin(),blob.rings.end(),[](const Ring& a,const Ring& b) {
        return std::abs(a.twice_area)>std::abs(b.twice_area);
    });
}

Blob make_blob(const Runs& runs,int top) {
    int x=runs[top].left, y=runs[top].row, right=runs[top].right, bottom=y+1;
    for (int k=runs[top].next; k>=0; k=runs[k].next) {
        x=std::min(x,runs[k].left);
        right=std::max(right,runs[k].right);
        bottom=runs[k].row+1;
    }
    Blob b{x,y,right-x,bottom-y,{},{}};
    b.pixels.resize(static_cast<std::size_t>(b.w)*b.h);
    for (int k=top; k>=0; k=runs[k].next) {
        const auto& r=runs[k];
        auto dst=b.pixels.begin()+(r.row-y)*b.w;
        std::fill(dst+(r.left-x),dst+(r.right-x),Byte{1});
    }
    trace(b);
    return b;
}

py::tuple as_ring(const Ring& r, const std::vector<py::float_>& coords) {
    py::tuple ring(r.corners.size());
    std::size_t i=0;
    for (auto p: r.corners) {
        if (coords.empty()) ring[i++]=py::make_tuple(double(p.x),double(p.y));
        else ring[i++]=py::make_tuple(coords[p.x],coords[p.y]);
    }
    return ring;
}

// Input is a contiguous two-dimensional boolean array. pybind11 pins it
// while batches run without the GIL. Progress may raise to cancel a batch.
py::list extract(py::array_t<bool,py::array::c_style> pixels, int minimum, int maximum,
                 std::size_t budget, const py::object& progress) {
    if (pixels.ndim()!=2 || pixels.size()>std::numeric_limits<int>::max()/2 ||
            pixels.shape(0)<1 || pixels.shape(1)<1 || minimum<1 || maximum<0 ||
            (maximum && maximum<minimum))
        throw py::value_error("Invalid binary raster or component area range");
    const int h=static_cast<int>(pixels.shape(0)), w=static_cast<int>(pixels.shape(1));
    const auto* data=reinterpret_cast<const Byte*>(pixels.data());
    Runs runs;
    // A second streaming pass avoids large transient vector reallocations and
    // allows Windows to check available memory before allocating the run map.
    std::size_t nruns=0;
    {
        py::gil_scoped_release release;
        for (int y=0; y<h; ++y) {
            const Byte* row=data+y*w;
            nruns+=row[0]!=0;
            for (int x=1;x<w;++x) nruns+=row[x] && !row[x-1];
        }
    }
    if (!progress.is_none()) progress("准备连通区域",0,nruns);
    runs.reserve(nruns);
    int previous=0;
    for (int row=0; row<h; row+=128) {
        if (!progress.is_none()) progress("标记连通区域",row,h);
        py::gil_scoped_release release;
        for (int y=row;y<std::min(row+128,h);++y) scan(runs,data+y*w,w,y,previous);
    }
    std::vector<int> keep;
    {
        py::gil_scoped_release release;
        // Reverse insertion links each component's runs in raster order.
        for (int k=static_cast<int>(runs.size())-1; k>=0; --k) {
            const int r=root(runs,k);
            const int area=runs[r].area;
            if (area<minimum || (maximum && area>maximum)) continue;
            if (r==k) keep.push_back(r);
            else {
                runs[k].next=runs[r].next;
                runs[r].next=k;
            }
        }
        std::reverse(keep.begin(),keep.end());
    }
    if (!progress.is_none()) progress("追踪颗粒轮廓",0,keep.size());
    std::vector<py::float_> coords;
    if (std::max(w,h)<=65536) {
        coords.reserve(std::max(w,h)+1);
        for (int i=0;i<=std::max(w,h);++i) coords.emplace_back(double(i));
    }
    py::list out;
    std::vector<Blob> batch;
    for (std::size_t i=0; i<keep.size();) {
        batch.clear();
        {
            py::gil_scoped_release release;
            std::size_t size=0;
            while (batch.size()<256 && i<keep.size() && size<1048576) {
                batch.push_back(make_blob(runs,keep[i++]));
                size+=batch.back().pixels.size();
            }
        }
        for (const Blob& b: batch) {
            if (b.rings.empty()) throw std::runtime_error("Expected an exterior ring");
            py::tuple holes(b.rings.size()-1);
            for (std::size_t j=1;j<b.rings.size();++j)
                holes[j-1]=as_ring(b.rings[j],coords);
            py::object mask=py::none();
            if (b.pixels.size()<=budget) {
                mask=py::bytes(reinterpret_cast<const char*>(b.pixels.data()),b.pixels.size());
                budget-=b.pixels.size();
            }
            out.append(py::make_tuple(as_ring(b.rings.front(),coords), holes, b.x,b.y,b.w,mask));
        }
        if (!progress.is_none()) progress("追踪颗粒轮廓",i,keep.size());
    }
    return out;
}

// Reopening a dense project: reconstruct an integer, axis-aligned contour
// without allocating a NumPy array for each edge. Anything outside this exact
// subset uses the scalar reference fill, including fractional edits and holes.
py::object orthogonal(const py::tuple& points, int width, int height, std::size_t budget) {
    if (points.size()<3 || points.size()>262144 || width<=0 || height<=0) return py::none();
    int x0=width, y0=height, x1=0, y1=0;
    std::vector<Point> vertices;
    vertices.reserve(points.size());
    for (auto p: points) {
        if (!PyTuple_Check(p.ptr()) || PyTuple_GET_SIZE(p.ptr())!=2) return py::none();
        double x=py::cast<double>(p[py::int_(0)]), y=py::cast<double>(p[py::int_(1)]);
        if (!(x>=0 && y>=0 && x<=width && y<=height && std::floor(x)==x && std::floor(y)==y))
            return py::none();
        Point v{static_cast<int>(x),static_cast<int>(y)};
        vertices.push_back(v);
        x0=std::min(x0,v.x); y0=std::min(y0,v.y);
        x1=std::max(x1,v.x); y1=std::max(y1,v.y);
    }
    int w=x1-x0, h=y1-y0;
    std::size_t bytes=static_cast<std::size_t>(w)*h;
    if (!bytes || bytes>budget || bytes>1048576) return py::none();
    std::vector<Byte> mask(bytes);
    auto prev=vertices.back();
    std::size_t steps=0;
    for (auto v: vertices) {
        if (v.y!=prev.y) {
            if (v.x!=prev.x) return py::none();
            steps+=std::abs(v.y-prev.y);
            if (steps>2097152) return py::none();
            if (v.x<x1)
                for (int y=std::min(v.y,prev.y); y<std::max(v.y,prev.y); ++y)
                    mask[(y-y0)*w+(v.x-x0)]^=1;
        }
        prev=v;
    }
    bool filled=false;
    for (int y=0; y<h; ++y) {
        for (int x=1; x<w; ++x) mask[y*w+x]^=mask[y*w+x-1];
        if (!filled)
            for (int x=0; x<w; ++x) if (mask[y*w+x]) { filled=true; break; }
    }
    if (!filled) return py::none();
    return py::make_tuple(x0,y0,w,py::bytes(reinterpret_cast<const char*>(mask.data()),bytes));
}
} // namespace

PYBIND11_MODULE(_raster, module) {
    module.doc()="Four-connected raster tracing for PetroContour.";
    module.def("extract",&extract,py::arg("pixels").noconvert(),py::arg("minimum"),
               py::arg("maximum"),py::arg("budget"),py::arg("progress")=py::none());
    module.def("orthogonal",&orthogonal);
}
