import ij.IJ;
import ij.measure.Measurements;
import ij.process.ByteProcessor;
import ij.process.ImageStatistics;

import java.awt.image.BufferedImage;
import java.awt.image.Raster;
import java.io.BufferedReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import javax.imageio.ImageIO;

/**
 * Measure exact one-band instance rasters with the ImageJ 1.x Analyze > Measure
 * statistics class. Coordinates use ImageJ's default top-left origin. Ellipse
 * angle is left in ImageJ's convention for the caller to convert and compare.
 */
class ImageJMaskMeasurements {
    public static void main(String[] args) throws Exception {
        System.out.println(IJ.getVersion());
        try (BufferedReader source = Files.newBufferedReader(Path.of(args[0]), StandardCharsets.UTF_8)) {
            for (String line; (line = source.readLine()) != null; ) {
                String[] fields = line.split("\t", -1);
                if (fields.length != 5) {
                    throw new IllegalArgumentException("Malformed staging row: " + line);
                }
                String index = fields[0];
                Path imagePath = Path.of(fields[1]);
                int offsetX = Integer.parseInt(fields[2]);
                int offsetY = Integer.parseInt(fields[3]);
                boolean fitEllipse = Boolean.parseBoolean(fields[4]);
                System.out.println(measure(index, imagePath, offsetX, offsetY, fitEllipse));
            }
        }
    }

    private static String measure(String index, Path path, int offsetX, int offsetY, boolean fitEllipse)
        throws Exception {
        BufferedImage image = ImageIO.read(path.toFile());
        if (image == null || image.getRaster().getNumBands() != 1) {
            throw new IllegalArgumentException("Expected a one-band grayscale mask: " + path);
        }
        int width = image.getWidth();
        int height = image.getHeight();
        Raster raster = image.getRaster();
        byte[] bytes = new byte[Math.multiplyExact(width, height)];
        int nonzero = 0;
        for (int y = 0; y < height; y++) {
            for (int x = 0; x < width; x++) {
                if (raster.getSample(x, y, 0) != 0) {
                    bytes[y * width + x] = (byte)255;
                    nonzero++;
                }
            }
        }
        if (nonzero == 0) {
            return index + "\t0\t\t\t\t\t";
        }

        ByteProcessor processor = new ByteProcessor(width, height, bytes, null);
        // Pass the supplied mask directly so ImageJ fits the exact foreground
        // cells, including holes, without converting to a threshold outline.
        processor.setMask(new ByteProcessor(width, height, bytes, null));
        int flags = Measurements.AREA | Measurements.CENTROID;
        if (fitEllipse) {
            flags |= Measurements.ELLIPSE;
        }
        ImageStatistics stats = ImageStatistics.getStatistics(processor, flags, null);
        if (stats.pixelCount != nonzero) {
            throw new IllegalStateException(
                "ImageJ mask area disagrees with foreground raster in " + path
                + ": " + stats.pixelCount + " != " + nonzero
            );
        }
        return index + "\t" + stats.area
            + "\t" + (stats.xCentroid + offsetX) + "\t" + (stats.yCentroid + offsetY)
            + "\t" + (fitEllipse ? Double.toString(stats.major) : "")
            + "\t" + (fitEllipse ? Double.toString(stats.minor) : "")
            + "\t" + (fitEllipse ? Double.toString(stats.angle) : "");
    }
}
