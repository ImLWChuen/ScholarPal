import React, { useEffect, useState } from "react";
import { ChevronRight } from "lucide-react";
import { CampusPhotoSlide, LOGIN_CAMPUS_PHOTOS } from "./campusPhotos";

interface ScholarPalCampusPhotoProps {
  align?: "left" | "right";
  objectPosition?: string;
  slides?: CampusPhotoSlide[];
  intervalMs?: number;
  showControls?: boolean;
}

export const ScholarPalCampusPhoto: React.FC<ScholarPalCampusPhotoProps> = ({
  align = "left",
  objectPosition,
  slides = LOGIN_CAMPUS_PHOTOS,
  intervalMs = 10000,
  showControls = true,
}) => {
  const [activeIndex, setActiveIndex] = useState(0);
  const [timerResetKey, setTimerResetKey] = useState(0);

  const slideCount = slides.length;

  useEffect(() => {
    if (slideCount <= 1) return;

    const id = window.setInterval(() => {
      setActiveIndex((prev) => (prev + 1) % slideCount);
    }, intervalMs);

    return () => window.clearInterval(id);
  }, [slideCount, intervalMs, timerResetKey]);

  const handleNext = () => {
    if (slideCount <= 1) return;
    setActiveIndex((prev) => (prev + 1) % slideCount);
    setTimerResetKey((prev) => prev + 1);
  };

  return (
    <div className="signin-photo-frame">
      <div
        className="signin-photo-track"
        style={{ transform: `translate3d(-${activeIndex * 100}%, 0, 0)` }}
      >
        {slides.map((slide, idx) => (
          <img
            key={slide.src}
            src={slide.src}
            alt={idx === activeIndex ? slide.alt : ""}
            aria-hidden={idx !== activeIndex}
            className="signin-photo-img signin-photo-slide"
            style={{ objectPosition: objectPosition || slide.objectPosition || "50% 24%" }}
          />
        ))}
      </div>
      <div className="signin-photo-gradient" aria-hidden="true" />
      <div className={`signin-photo-caption align-${align}`}>
        <p className="signin-photo-wordmark">ScholarPal</p>
        <p className="signin-photo-subtitle">Find and track scholarships</p>
      </div>

      {showControls && slideCount > 1 && (
        <div
          className={`signin-photo-controls ${
            align === "right" ? "controls-left" : "controls-right"
          }`}
        >
          <div className="signin-photo-dots" aria-hidden="true">
            {slides.map((slide, idx) => (
              <span
                key={slide.src}
                className={`signin-photo-dot ${idx === activeIndex ? "is-active" : ""}`}
              />
            ))}
          </div>
          <button
            type="button"
            className="signin-photo-next-btn"
            onClick={handleNext}
            aria-label={`Next campus photo (${activeIndex + 1} of ${slideCount})`}
          >
            <span>Next</span>
            <ChevronRight size={15} aria-hidden="true" />
          </button>
        </div>
      )}
    </div>
  );
};
