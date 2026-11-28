import './globals.css';

export const metadata = {
  title: 'Sujal Gaikwad — Portfolio',
  description: 'Software engineer portfolio'
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
