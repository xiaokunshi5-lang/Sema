//! Eight-direction resize geometry adapted from MIT `yuxino/Mimi` (commit `bce7164`).
//! Copyright (c) 2026 yuxino — MIT License.

use crate::windows::work_area::ScreenRect;
use serde::{Deserialize, Serialize};

pub struct SubtitleOverlayMetrics;

impl SubtitleOverlayMetrics {
    pub const DEFAULT_WIDTH: f64 = 580.0;
    pub const DEFAULT_HEIGHT: f64 = 240.0;
    pub const MIN_WIDTH: f64 = 360.0;
    pub const MIN_HEIGHT: f64 = 100.0;
    pub const MAX_WIDTH: f64 = 1200.0;
    pub const MAX_HEIGHT: f64 = 600.0;
    pub const COLLAPSED_WIDTH: f64 = 280.0;
    pub const COLLAPSED_HEIGHT: f64 = 54.0;
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum ResizeEdge {
    N,
    S,
    E,
    W,
    Ne,
    Nw,
    Se,
    Sw,
}

impl ResizeEdge {
    pub fn from_str_edge(raw: &str) -> Option<Self> {
        match raw.trim().to_ascii_lowercase().as_str() {
            "n" => Some(Self::N),
            "s" => Some(Self::S),
            "e" => Some(Self::E),
            "w" => Some(Self::W),
            "ne" => Some(Self::Ne),
            "nw" => Some(Self::Nw),
            "se" => Some(Self::Se),
            "sw" => Some(Self::Sw),
            _ => None,
        }
    }
}

pub fn clamp_expanded_size(width: f64, height: f64) -> (f64, f64) {
    (
        width.clamp(
            SubtitleOverlayMetrics::MIN_WIDTH,
            SubtitleOverlayMetrics::MAX_WIDTH,
        ),
        height.clamp(
            SubtitleOverlayMetrics::MIN_HEIGHT,
            SubtitleOverlayMetrics::MAX_HEIGHT,
        ),
    )
}

pub fn apply_resize_delta(
    start: ScreenRect,
    edge: ResizeEdge,
    dx: f64,
    dy: f64,
    work_area: ScreenRect,
) -> ScreenRect {
    let work_left = work_area.x;
    let work_top = work_area.y;
    let work_right = work_area.x + work_area.width;
    let work_bottom = work_area.y + work_area.height;
    let (base_min_w, base_min_h) = clamp_expanded_size(
        SubtitleOverlayMetrics::MIN_WIDTH,
        SubtitleOverlayMetrics::MIN_HEIGHT,
    );
    let (base_max_w, base_max_h) = clamp_expanded_size(
        SubtitleOverlayMetrics::MAX_WIDTH,
        SubtitleOverlayMetrics::MAX_HEIGHT,
    );
    let min_w = base_min_w.min(work_area.width).max(1.0);
    let min_h = base_min_h.min(work_area.height).max(1.0);
    let max_w = base_max_w.min(work_area.width).max(min_w);
    let max_h = base_max_h.min(work_area.height).max(min_h);

    let resizes_west = matches!(edge, ResizeEdge::W | ResizeEdge::Nw | ResizeEdge::Sw);
    let resizes_east = matches!(edge, ResizeEdge::E | ResizeEdge::Ne | ResizeEdge::Se);
    let (left, width) = if resizes_west {
        let anchor_right = (start.x + start.width).min(work_right);
        let available = (anchor_right - work_left).max(min_w);
        let width = (start.width - dx).clamp(min_w, max_w.min(available));
        (anchor_right - width, width)
    } else if resizes_east {
        let anchor_left = start
            .x
            .clamp(work_left, (work_right - min_w).max(work_left));
        let available = (work_right - anchor_left).max(min_w);
        let width = (start.width + dx).clamp(min_w, max_w.min(available));
        (anchor_left, width)
    } else {
        let width = start.width.clamp(min_w, max_w);
        let left = start
            .x
            .clamp(work_left, (work_right - width).max(work_left));
        (left, width)
    };

    let resizes_north = matches!(edge, ResizeEdge::N | ResizeEdge::Ne | ResizeEdge::Nw);
    let resizes_south = matches!(edge, ResizeEdge::S | ResizeEdge::Se | ResizeEdge::Sw);
    let (top, height) = if resizes_north {
        let anchor_bottom = (start.y + start.height).min(work_bottom);
        let available = (anchor_bottom - work_top).max(min_h);
        let height = (start.height - dy).clamp(min_h, max_h.min(available));
        (anchor_bottom - height, height)
    } else if resizes_south {
        let anchor_top = start.y.clamp(work_top, (work_bottom - min_h).max(work_top));
        let available = (work_bottom - anchor_top).max(min_h);
        let height = (start.height + dy).clamp(min_h, max_h.min(available));
        (anchor_top, height)
    } else {
        let height = start.height.clamp(min_h, max_h);
        let top = start
            .y
            .clamp(work_top, (work_bottom - height).max(work_top));
        (top, height)
    };

    ScreenRect {
        x: left,
        y: top,
        width,
        height,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn resize_clamps_above_max_and_below_min() {
        let work_area = ScreenRect {
            x: 0.0,
            y: 0.0,
            width: 1920.0,
            height: 1080.0,
        };
        let start = ScreenRect {
            x: 200.0,
            y: 120.0,
            width: 580.0,
            height: 240.0,
        };

        let oversized = apply_resize_delta(start, ResizeEdge::Se, 920.0, 560.0, work_area);
        assert_eq!(oversized.width, SubtitleOverlayMetrics::MAX_WIDTH);
        assert_eq!(oversized.height, SubtitleOverlayMetrics::MAX_HEIGHT);
        assert_eq!(oversized.x, 200.0);
        assert_eq!(oversized.y, 120.0);

        let undersized = apply_resize_delta(start, ResizeEdge::Se, -480.0, -200.0, work_area);
        assert_eq!(undersized.width, SubtitleOverlayMetrics::MIN_WIDTH);
        assert_eq!(undersized.height, SubtitleOverlayMetrics::MIN_HEIGHT);
    }

    #[test]
    fn north_west_resize_anchors_opposite_corner() {
        let work_area = ScreenRect {
            x: 0.0,
            y: 0.0,
            width: 1920.0,
            height: 1080.0,
        };
        let start = ScreenRect {
            x: 300.0,
            y: 300.0,
            width: 580.0,
            height: 240.0,
        };
        let shrunk = apply_resize_delta(start, ResizeEdge::Nw, 500.0, 500.0, work_area);
        assert_eq!(shrunk.width, SubtitleOverlayMetrics::MIN_WIDTH);
        assert_eq!(shrunk.height, SubtitleOverlayMetrics::MIN_HEIGHT);
        assert_eq!(shrunk.x + shrunk.width, start.x + start.width);
        assert_eq!(shrunk.y + shrunk.height, start.y + start.height);
    }

    #[test]
    fn edge_resize_clamps_at_work_area_without_shifting_opposite_edges() {
        let work_area = ScreenRect {
            x: 0.0,
            y: 0.0,
            width: 1920.0,
            height: 1080.0,
        };
        let start = ScreenRect {
            x: 1000.0,
            y: 700.0,
            width: 580.0,
            height: 240.0,
        };

        let southeast = apply_resize_delta(start, ResizeEdge::Se, 800.0, 400.0, work_area);
        assert_eq!(southeast.x, 1000.0);
        assert_eq!(southeast.y, 700.0);
        assert_eq!(southeast.width, 920.0);
        assert_eq!(southeast.height, 380.0);
        assert_eq!(southeast.x + southeast.width, 1920.0);
        assert_eq!(southeast.y + southeast.height, 1080.0);

        let near_origin = ScreenRect {
            x: 20.0,
            y: 20.0,
            width: 580.0,
            height: 240.0,
        };
        let northwest = apply_resize_delta(near_origin, ResizeEdge::Nw, -100.0, -100.0, work_area);
        assert_eq!(northwest.x, 0.0);
        assert_eq!(northwest.y, 0.0);
        assert_eq!(northwest.width, 600.0);
        assert_eq!(northwest.height, 260.0);
        assert_eq!(
            northwest.x + northwest.width,
            near_origin.x + near_origin.width
        );
        assert_eq!(
            northwest.y + northwest.height,
            near_origin.y + near_origin.height
        );
    }
}
