from locust import LoadTestShape
 
STAGES = [(120, 12), (300, 144), (480, 12), (660, 144), (840, 12)]  # (end_second, users)
SPAWN_RATE = 50
 
 
class BurstShape(LoadTestShape):
    def tick(self):
        t = self.get_run_time()
        for end, users in STAGES:
            if t < end:
                return users, SPAWN_RATE
        return None
