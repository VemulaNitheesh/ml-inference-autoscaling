from locust import LoadTestShape
 
STAGES = [(10, 11), (20, 21), (30, 32), (40, 43), (50, 53), (60, 64), (70, 75), (80, 85), (90, 96), (100, 107), (110, 117), (120, 128), (130, 139), (140, 149), (150, 160), (160, 171), (170, 181), (180, 192), (600, 192)]  # (end_second, users)
SPAWN_RATE = 50
 
 
class BurstShape(LoadTestShape):
    def tick(self):
        t = self.get_run_time()
        for end, users in STAGES:
            if t < end:
                return users, SPAWN_RATE
        return None
