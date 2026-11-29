from locust import LoadTestShape
 
STAGES = [(10, 1), (20, 2), (30, 3), (40, 4), (50, 5), (60, 6), (70, 7), (80, 8), (90, 9), (100, 10), (110, 11), (120, 12), (480, 12)]  # (end_second, users)
SPAWN_RATE = 50
 
 
class BurstShape(LoadTestShape):
    def tick(self):
        t = self.get_run_time()
        for end, users in STAGES:
            if t < end:
                return users, SPAWN_RATE
        return None
