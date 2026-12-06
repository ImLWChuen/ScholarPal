import React, { useEffect, useState } from "react";
import { ChevronRight, Pause, Play } from "lucide-react";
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
  const [isPaused, setIsPaused] = useState(false);
  const [timerResetKey, setTimerResetKey] = useState(0);

  const slideCount = slides.length;

  useEffect(() => {
    if (slideCount <= 1 || isPaused) return;

    const id = window.setInterval(() => {
      setActiveIndex((prev) => (prev + 1) % slideCount);
    }, intervalMs);

    return () => window.clearInterval(id);
  }, [slideCount, intervalMs, isPaused, timerResetKey]);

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
        <img
          src="/images/ScholarPal_Logo-02.svg"
          alt="ScholarPal"
          className="signin-photo-logo"
        />
        <p className="signin-photo-subtitle">Find and track scholarships</p>
      </div>

      {slideCount > 1 && (
        <div
          className={`signin-photo-controls ${
            align === "right" ? "controls-left" : "controls-right"
          }`}
        >
          {showControls && (
            <div className="signin-photo-dots" aria-hidden="true">
              {slides.map((slide, idx) => (
                <span
                  key={slide.src}
                  className={`signin-photo-dot ${idx === activeIndex ? "is-active" : ""}`}
                />
              ))}
            </div>
          )}
          <button
            type="button"
            className="signin-photo-pause-btn"
            onClick={() => setIsPaused((prev) => !prev)}
            aria-label={isPaused ? "Resume photo slideshow" : "Pause photo slideshow"}
            aria-pressed={isPaused}
          >
            {isPaused ? <Play size={14} aria-hidden="true" /> : <Pause size={14} aria-hidden="true" />}
          </button>
          {showControls && (
            <button
              type="button"
              className="signin-photo-next-btn"
              onClick={handleNext}
              aria-label={`Next campus photo (${activeIndex + 1} of ${slideCount})`}
            >
              <span>Next</span>
              <ChevronRight size={15} aria-hidden="true" />
            </button>
          )}
        </div>
      )}
    </div>
  );
};
