package lab.javaapp;

import java.util.Map;
import java.util.concurrent.ThreadLocalRandom;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.web.bind.annotation.*;

@RestController
public class PriceController {
    private static final Logger log = LoggerFactory.getLogger(PriceController.class);

    @GetMapping("/price/{sku}")
    public Map<String, Object> price(@PathVariable String sku) throws InterruptedException {
        Thread.sleep(ThreadLocalRandom.current().nextInt(20, 120));
        double price = ThreadLocalRandom.current().nextDouble(10, 500);
        log.info("price computed sku={} price={}", sku, price);
        return Map.of("sku", sku, "price", Math.round(price * 100) / 100.0);
    }
}
