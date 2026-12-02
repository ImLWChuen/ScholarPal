export interface CampusPhotoSlide {
  src: string;
  alt: string;
  objectPosition?: string;
}

export const LOGIN_CAMPUS_PHOTOS: CampusPhotoSlide[] = [
  {
    src: "/images/campus-library-students.jpg",
    alt: "University students studying together in a naturally lit campus library",
    objectPosition: "52% 24%",
  },
  {
    src: "/images/login-students-studying.jpg",
    alt: "University students celebrating together around a laptop and books in the library",
    objectPosition: "50% 28%",
  },
  {
    src: "/images/login-library-books.jpg",
    alt: "Three university students studying together surrounded by library books",
    objectPosition: "50% 25%",
  },
];

export const REGISTER_CAMPUS_PHOTOS: CampusPhotoSlide[] = [
  {
    src: "/images/register-library-discussion.jpg",
    alt: "Diverse university students engaged in discussion at a library table",
    objectPosition: "48% 24%",
  },
  {
    src: "/images/register-library-shelves.jpg",
    alt: "Students collaborating at a campus library desk near bookshelves",
    objectPosition: "50% 26%",
  },
  {
    src: "/images/register-library-group.jpg",
    alt: "Students seated together reviewing coursework in a university library",
    objectPosition: "50% 24%",
  },
];
